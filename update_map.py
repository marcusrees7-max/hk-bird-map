from base64 import b64decode, b64encode
import html
import io
import json
import os
from pathlib import Path
import time
import folium
import pandas as pd
import requests

REPO_OWNER = "marcusrees7-max"
REPO_NAME = "hk-bird-map"
BRANCH = "main"

SIGHTINGS_REPO_PATH = "data/hk_sightings.csv"
LIFE_LIST_REPO_PATH = "data/ebird_world_life_list.csv"
MAP_REPO_PATH = "hk_sightings_map.html"
LOCAL_MAP_PATH = Path("hk_sightings_map.html")


def require_env(name: str) -> str:
  value = os.environ.get(name)
  if not value:
    raise RuntimeError(f"Missing required environment variable: {name}")
  return value


def get_github_sha(
    path: str, gh_headers: dict[str, str], branch: str = BRANCH
) -> str | None:
  """Fetch the current blob SHA for a file in the repo (returns None if missing)."""
  url = f"https://api.github.com/repos/{REPO_OWNER}/{REPO_NAME}/contents/{path}"
  resp = requests.get(url, headers=gh_headers, params={"ref": branch}, timeout=30)
  if resp.status_code == 404:
    return None
  resp.raise_for_status()
  payload = resp.json()
  if isinstance(payload, dict):
    return payload.get("sha")
  return None


def fetch_github_file(
    path: str,
    gh_headers: dict[str, str],
    github_token: str,
    branch: str = BRANCH,
) -> tuple[bytes, str | None]:
  """Download raw bytes (even > 1 MB) and current blob SHA for a file in the repo."""
  sha = get_github_sha(path, gh_headers, branch=branch)
  if sha is None:
    return b"", None

  raw_url = (
      f"https://raw.githubusercontent.com/{REPO_OWNER}/{REPO_NAME}/{branch}/{path}"
  )
  raw_headers = {"Authorization": f"Bearer {github_token}"}
  resp = requests.get(raw_url, headers=raw_headers, timeout=30)
  resp.raise_for_status()
  return resp.content, sha


def upsert_github_file(
    path: str,
    raw_bytes: bytes,
    message: str,
    gh_headers: dict[str, str],
    sha: str | None = None,
    branch: str = BRANCH,
) -> str:
  """Create or update a file in the repo and return the new blob SHA."""
  url = f"https://api.github.com/repos/{REPO_OWNER}/{REPO_NAME}/contents/{path}"
  body = {
      "message": message,
      "content": b64encode(raw_bytes).decode("ascii"),
      "branch": branch,
  }
  if sha:
    body["sha"] = sha

  resp = requests.put(url, headers=gh_headers, json=body, timeout=30)
  resp.raise_for_status()
  return resp.json()["content"]["sha"]


def build_map_html(target_sightings: pd.DataFrame) -> str:
  hk_map = folium.Map(location=[22.3193, 114.1694], zoom_start=11)
  recency_windows = [1, 2, 3, 7, 14, 30]

  sightings_dated = target_sightings.copy()
  sightings_dated["date"] = pd.to_datetime(sightings_dated["date"])
  ref_date = sightings_dated["date"].max()

  windows_data = {}
  for days_back in recency_windows:
    window_sightings = sightings_dated[
        (ref_date - sightings_dated["date"]).dt.days <= days_back
    ]
    grouped_window = (
        window_sightings.groupby(["lat", "lng"])
        .agg({
            "comName": "unique",
            "locName": "last",
        })
        .reset_index()
    )
    markers = []
    for _, row in grouped_window.iterrows():
      species_list = sorted(row["comName"])
      loc_name = html.escape(str(row["locName"]))
      count = len(species_list)
      items_html = "".join(f"<li>{html.escape(sp)}</li>" for sp in species_list)
      popup_html = f"""
        <div style="font-family: sans-serif; min-width: 180px; max-height: 240px; overflow-y: auto;">
            <strong>{loc_name}</strong><br>
            <span style="color: #555; font-size: 12px;">{count} target species</span>
            <ul style="margin: 6px 0 0 16px; padding: 0; font-size: 12px;">
                {items_html}
            </ul>
        </div>
        """
      markers.append({
          "lat": float(row["lat"]),
          "lng": float(row["lng"]),
          "radius": float(2 + 3 * count**0.5),
          "popup": popup_html,
      })
    windows_data[str(days_back)] = markers

  map_js_name = hk_map.get_name()
  windows_json = json.dumps(windows_data)
  labels_json = json.dumps([f"Last {d} days" for d in recency_windows])
  keys_json = json.dumps([str(d) for d in recency_windows])

  tick_options_html = "".join(
      f'<option value="{idx}" label="{html.escape(f"{d}d")}"></option>'
      for idx, d in enumerate(recency_windows)
  )
  tick_labels_html = "".join(
      f"<span>{html.escape(f'{d}d')}</span>" for d in recency_windows
  )

  slider_html = f"""
<div id="recency-control" style="
    position: fixed;
    top: 24px;
    right: 24px;
    z-index: 9999;
    background: white;
    padding: 12px 16px;
    border-radius: 8px;
    box-shadow: 0 2px 8px rgba(0,0,0,0.25);
    font-family: sans-serif;
    min-width: 210px;
">
    <div style="font-weight: 600; font-size: 13px; margin-bottom: 6px;">
        Sightings Window: <span id="recency-label">Last 5 days</span>
    </div>
    <input id="recency-slider" list="recency-ticks" type="range"
           min="0" max="{len(recency_windows) - 1}" value="1" step="1"
           style="width: 100%; cursor: pointer; margin: 0;">
    <datalist id="recency-ticks">
        {tick_options_html}
    </datalist>
    <div style="
        display: flex;
        justify-content: space-between;
        font-size: 11px;
        color: #555;
        margin-top: 4px;
    ">
        {tick_labels_html}
    </div>
</div>
<script>
(function() {{
    const windowsData = {windows_json};
    const windowLabels = {labels_json};
    const windowKeys = {keys_json};

    function initSlider() {{
        const mapObj = window["{map_js_name}"];
        if (!mapObj) {{
            setTimeout(initSlider, 50);
            return;
        }}

        // Single dedicated LayerGroup that we completely clear on every slider change
        const activeLayer = L.layerGroup().addTo(mapObj);

        function renderWindow(idx) {{
            const key = windowKeys[idx];
            document.getElementById("recency-label").textContent = windowLabels[idx];

            // Wipe ALL existing markers before adding the new window's markers
            activeLayer.clearLayers();

            (windowsData[key] || []).forEach(m => {{
                L.circleMarker([m.lat, m.lng], {{
                    radius: m.radius,
                    color: "#d93005",
                    fill: true,
                    fillColor: "#d93005",
                    fillOpacity: 0.9
                }})
                .bindPopup(m.popup, {{ maxWidth: 280 }})
                .addTo(activeLayer);
            }});
        }}

        const slider = document.getElementById("recency-slider");
        // Prevent map dragging/zooming when interacting with the slider
        L.DomEvent.disableClickPropagation(document.getElementById("recency-control"));

        slider.addEventListener("input", function(e) {{
            renderWindow(parseInt(e.target.value, 10));
        }});

        // Render initial default (index 1 -> Last 5 days)
        renderWindow(1);
    }}

    initSlider();
}})();
</script>
"""
  hk_map.get_root().html.add_child(folium.Element(slider_html))
  return hk_map.get_root().render()


def main() -> None:
  ebird_api_key = require_env("EBIRD_API_KEY")
  github_token = require_env("GITHUB_TOKEN")

  ebird_headers = {"X-eBirdApiToken": ebird_api_key}
  gh_headers = {
      "Authorization": f"Bearer {github_token}",
      "Accept": "application/vnd.github+json",
  }

  sightings_bytes, sightings_sha = fetch_github_file(
      SIGHTINGS_REPO_PATH, gh_headers, github_token
  )
  sightings_df = pd.read_csv(io.BytesIO(sightings_bytes))
  sightings_df["obsDt"] = pd.to_datetime(sightings_df["obsDt"], format="mixed")

  latest_sighting = sightings_df["obsDt"].max()
  days_since_run = max(
      1, pd.Timedelta(pd.Timestamp.now(tz="Asia/Hong_Kong").tz_localize(None) - latest_sighting).days
  )
  days_back = max(7, min(30, days_since_run))

  recent_url = "https://api.ebird.org/v2/data/obs/HK/recent"
  recent_response = requests.get(
      recent_url, headers=ebird_headers, params={"back": days_back}, timeout=30
  )
  recent_response.raise_for_status()
  recent_json = recent_response.json()
  species_codes = pd.DataFrame(recent_json)["speciesCode"] if recent_json else pd.Series(dtype=str)

  sc_params = {"back": days_back, "includeProvisional": True}
  sightings: list[dict] = []
  unique_codes = list(species_codes.unique())
  for i, sc in enumerate(unique_codes, start=1):
    sc_url = f"{recent_url}/{sc}"
    sc_response = requests.get(
        sc_url, headers=ebird_headers, params=sc_params, timeout=30
    )
    sc_response.raise_for_status()
    sightings += sc_response.json()
    time.sleep(0.5)
    if i % 10 == 0:
      print(f"{i} species queried")

  new_sightings_df = pd.DataFrame(sightings)

  combined_df = pd.concat(
      [sightings_df.drop(columns=["loc"], errors="ignore"), new_sightings_df],
      ignore_index=True,
  )
  combined_df["obsDt"] = pd.to_datetime(combined_df["obsDt"], format="mixed")
  sightings_df = (
      combined_df.drop_duplicates(
          subset=["subId", "speciesCode", "obsDt", "lat", "lng"]
      )
      .drop(columns=["loc"], errors="ignore")
      .sort_values("obsDt")
      .reset_index(drop=True)
  )

  # Format obsDt cleanly as ISO string for consistent CSV round-trips
  export_df = sightings_df.copy()
  export_df["obsDt"] = export_df["obsDt"].dt.strftime("%Y-%m-%d %H:%M")
  sightings_csv_bytes = export_df.to_csv(index=False).encode("utf-8")
  sightings_sha = upsert_github_file(
      path=SIGHTINGS_REPO_PATH,
      raw_bytes=sightings_csv_bytes,
      message="Update data/hk_sightings.csv",
      gh_headers=gh_headers,
      sha=sightings_sha,
  )

  life_list_bytes, _ = fetch_github_file(
      LIFE_LIST_REPO_PATH, gh_headers, github_token
  )
  my_life_list_df = pd.read_csv(io.BytesIO(life_list_bytes))
  my_seen_species = set(my_life_list_df["Scientific Name"])

  target_sightings = sightings_df[
      ~sightings_df["sciName"].isin(my_seen_species)
  ].reset_index(drop=True)
  target_sightings["date"] = target_sightings["obsDt"].dt.date

  map_html = build_map_html(target_sightings)
  _, map_sha = fetch_github_file(MAP_REPO_PATH, gh_headers, github_token)
  upsert_github_file(
      path=MAP_REPO_PATH,
      raw_bytes=map_html.encode("utf-8"),
      message="Update hk_sightings_map.html",
      gh_headers=gh_headers,
      sha=map_sha,
  )
  print("Updated data/hk_sightings.csv and hk_sightings_map.html on GitHub.")


if __name__ == "__main__":
  main()
