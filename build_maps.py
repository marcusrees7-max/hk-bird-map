import html
import io
import json
import folium
import pandas as pd

from config import (
    INDEX_REPO_PATH,
    LIFE_LIST_REPO_PATH,
    OVERRIDES_REPO_PATH, 
    LOCATIONS,
    fetch_github_file,
    get_github_sha,
    require_env,
    upsert_github_file,
)


def build_region_switcher_html(current_loc: dict) -> str:
  links_html = "".join(
      f'<a href="{html.escape(item["output_html"])}" style="'
      "padding: 5px 11px; border-radius: 999px; text-decoration: none; font-size: 12px; "
      f'font-weight: {"600" if item["slug"] == current_loc["slug"] else "400"}; '
      f'background: {"#1a73e8" if item["slug"] == current_loc["slug"] else "#f1f3f4"}; '
      f'color: {"#ffffff" if item["slug"] == current_loc["slug"] else "#202124"};">'
      f'{html.escape(item["name"])}</a>'
      for item in LOCATIONS
  )
  return f"""
<div id="region-switcher" style="
    position: fixed;
    bottom: 24px;
    left: 16px;
    z-index: 9999;
    background: white;
    padding: 6px 8px;
    border-radius: 999px;
    box-shadow: 0 2px 8px rgba(0,0,0,0.25);
    font-family: sans-serif;
    display: flex;
    gap: 6px;
    white-space: nowrap;
">
    {links_html}
</div>
"""


def _build_windows_data(
    df: pd.DataFrame, recency_windows: list[int], mode_label: str
) -> dict[str, list[dict]]:
  windows: dict[str, list[dict]] = {str(d): [] for d in recency_windows}
  if df.empty:
    return windows

  dated = df.copy()
  dated["date"] = pd.to_datetime(dated["date"])
  ref_date = dated["date"].max()

  for days_back in recency_windows:
    window_df = dated[(ref_date - dated["date"]).dt.days <= days_back]
    if window_df.empty:
      continue

    grouped = (
        window_df.groupby(["lat", "lng"])
        .agg({"comName": "unique", "locName": "last"})
        .reset_index()
    )
    markers = []
    for _, row in grouped.iterrows():
      species_list = sorted(row["comName"])
      loc_name = html.escape(str(row["locName"]))
      count = len(species_list)
      items_html = "".join(f"<li>{html.escape(sp)}</li>" for sp in species_list)
      popup_html = f"""
        <div style="font-family: sans-serif; min-width: 180px; max-height: 240px; overflow-y: auto;">
            <strong>{loc_name}</strong><br>
            <span style="color: #555; font-size: 12px;">{count} {mode_label}</span>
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
    windows[str(days_back)] = markers

  return windows


def build_map_html(
    all_sightings: pd.DataFrame,
    target_sightings: pd.DataFrame,
    loc: dict,
) -> str:
  fmap = folium.Map(location=loc["center"], zoom_start=loc["zoom"])
  recency_windows = [1, 2, 3, 7, 14, 30]

  datasets = {
      "targets": _build_windows_data(target_sightings, recency_windows, "target species"),
      "all": _build_windows_data(all_sightings, recency_windows, "species"),
  }

  map_js_name = fmap.get_name()
  datasets_json = json.dumps(datasets)
  labels_json = json.dumps([f"Last {d} days" for d in recency_windows])
  keys_json = json.dumps([str(d) for d in recency_windows])

  tick_options_html = "".join(
      f'<option value="{idx}" label="{html.escape(f"{d}d")}"></option>'
      for idx, d in enumerate(recency_windows)
  )
  tick_labels_html = "".join(
      f"<span>{html.escape(f'{d}d')}</span>" for d in recency_windows
  )

  control_html = f"""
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
    min-width: 215px;
">
    <div style="display: flex; gap: 6px; margin-bottom: 10px;">
        <button id="mode-targets" type="button" style="
            flex: 1; padding: 5px 8px; border: none; border-radius: 999px;
            font-size: 12px; font-weight: 600; cursor: pointer;
            background: #d93005; color: #ffffff;
        ">Targets</button>
        <button id="mode-all" type="button" style="
            flex: 1; padding: 5px 8px; border: none; border-radius: 999px;
            font-size: 12px; font-weight: 400; cursor: pointer;
            background: #f1f3f4; color: #202124;
        ">All Species</button>
    </div>
    <div style="font-weight: 600; font-size: 13px; margin-bottom: 6px;">
        Sightings Window: <span id="recency-label">Last 2 days</span>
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
    const datasets = {datasets_json};
    const windowLabels = {labels_json};
    const windowKeys = {keys_json};
    let currentMode = "targets";
    let currentIdx = 1;

    function initControls() {{
        const mapObj = window["{map_js_name}"];
        if (!mapObj) {{
            setTimeout(initControls, 50);
            return;
        }}

        const activeLayer = L.layerGroup().addTo(mapObj);
        const btnTargets = document.getElementById("mode-targets");
        const btnAll = document.getElementById("mode-all");

        function updateToggleStyles() {{
            if (currentMode === "targets") {{
                btnTargets.style.background = "#d93005";
                btnTargets.style.color = "#ffffff";
                btnTargets.style.fontWeight = "600";
                btnAll.style.background = "#f1f3f4";
                btnAll.style.color = "#202124";
                btnAll.style.fontWeight = "400";
            }} else {{
                btnAll.style.background = "#1a73e8";
                btnAll.style.color = "#ffffff";
                btnAll.style.fontWeight = "600";
                btnTargets.style.background = "#f1f3f4";
                btnTargets.style.color = "#202124";
                btnTargets.style.fontWeight = "400";
            }}
        }}

        function renderMap() {{
            const key = windowKeys[currentIdx];
            document.getElementById("recency-label").textContent = windowLabels[currentIdx];
            activeLayer.clearLayers();

            const markerColor = currentMode === "targets" ? "#d93005" : "#1a73e8";
            const markers = (datasets[currentMode] && datasets[currentMode][key]) || [];

            markers.forEach(m => {{
                L.circleMarker([m.lat, m.lng], {{
                    radius: m.radius,
                    color: markerColor,
                    fill: true,
                    fillColor: markerColor,
                    fillOpacity: 0.85
                }})
                .bindPopup(m.popup, {{ maxWidth: 280 }})
                .addTo(activeLayer);
            }});
        }}

        L.DomEvent.disableClickPropagation(document.getElementById("recency-control"));
        const switcher = document.getElementById("region-switcher");
        if (switcher) {{
            L.DomEvent.disableClickPropagation(switcher);
        }}

        btnTargets.addEventListener("click", function() {{
            currentMode = "targets";
            updateToggleStyles();
            renderMap();
        }});

        btnAll.addEventListener("click", function() {{
            currentMode = "all";
            updateToggleStyles();
            renderMap();
        }});

        document.getElementById("recency-slider").addEventListener("input", function(e) {{
            currentIdx = parseInt(e.target.value, 10);
            renderMap();
        }});

        updateToggleStyles();
        renderMap();
    }}

    initControls();
}})();
</script>
"""
  fmap.get_root().html.add_child(folium.Element(build_region_switcher_html(loc)))
  fmap.get_root().html.add_child(folium.Element(control_html))
  return fmap.get_root().render()


def main() -> None:
  github_token = require_env("GITHUB_TOKEN")
  gh_headers = {
      "Authorization": f"Bearer {github_token}",
      "Accept": "application/vnd.github+json",
  }

  life_list_bytes, _ = fetch_github_file(
      LIFE_LIST_REPO_PATH, gh_headers, github_token
  )
  my_life_list_df = pd.read_csv(io.BytesIO(life_list_bytes))
  my_seen_species = set(my_life_list_df["Scientific Name"])

  overrides_bytes, _ = fetch_github_file(
     OVERRIDES_REPO_PATH, gh_headers, github_token
  )
  override_common_names = set()
  if overrides_bytes:
    override_common_names = {
        line.strip().lower()
        for line in overrides_bytes.decode("utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
  }
  
  for loc in LOCATIONS:
    print(f"--- Building map for {loc['name']} ---")
    sightings_bytes, _ = fetch_github_file(
        loc["output_csv"], gh_headers, github_token
    )

    if sightings_bytes:
      all_sightings = pd.read_csv(io.BytesIO(sightings_bytes))
      all_sightings["obsDt"] = pd.to_datetime(all_sightings["obsDt"], format="mixed")
      all_sightings["date"] = all_sightings["obsDt"].dt.date

      target_sightings = all_sightings[
    ~all_sightings["sciName"].isin(my_seen_species)
    & ~all_sightings["comName"].str.lower().isin(override_common_names)
].reset_index(drop=True)
    else:
      all_sightings = pd.DataFrame()
      target_sightings = pd.DataFrame()

    map_html = build_map_html(all_sightings, target_sightings, loc)
    map_sha = get_github_sha(loc["output_html"], gh_headers)
    upsert_github_file(
        path=loc["output_html"],
        raw_bytes=map_html.encode("utf-8"),
        message=f"Rebuild {loc['output_html']}",
        gh_headers=gh_headers,
        sha=map_sha,
    )
    print(f"Updated {loc['output_html']} on GitHub.")

  default_map = LOCATIONS[0]["output_html"]
  index_html = (
      "<!doctype html>\n"
      f'<meta http-equiv="refresh" content="0; url={html.escape(default_map)}">\n'
      "<title>Target Sightings Map</title>\n"
      f'<p>Redirecting to <a href="{html.escape(default_map)}">{html.escape(default_map)}</a>...</p>\n'
  )
  index_sha = get_github_sha(INDEX_REPO_PATH, gh_headers)
  upsert_github_file(
      path=INDEX_REPO_PATH,
      raw_bytes=index_html.encode("utf-8"),
      message="Update index.html redirect",
      gh_headers=gh_headers,
      sha=index_sha,
  )


if __name__ == "__main__":
  main()
