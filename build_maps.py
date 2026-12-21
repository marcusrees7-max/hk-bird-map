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
      "padding: 5px 11px; border-radius: 999px; text-decoration: none;"
      " font-size: 12px; "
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

      items_html = "".join(
          '<li class="species-popup-item"'
          f' data-species="{html.escape(sp, quote=True)}" style="cursor:'
          ' pointer; padding: 1px 0;">'
          f"{html.escape(sp)}</li>"
          for sp in species_list
      )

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
          "species": species_list,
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
      "targets": _build_windows_data(
          target_sightings, recency_windows, "target species"
      ),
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
    <style>
        .species-popup-item:hover {{
            text-decoration: underline;
            color: #1a73e8;
        }}
        .species-list-item {{
            padding: 5px 8px;
            cursor: pointer;
            font-size: 12px;
            border-bottom: 1px solid #f1f3f4;
        }}
        .species-list-item:hover {{
            background: #f1f3f4;
        }}
        .species-list-item.active {{
            background: #e8f0fe;
            color: #1a73e8;
            font-weight: 600;
        }}
    </style>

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
        min-width: 225px;
        max-width: 255px;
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
        <input id="recency-slider" list="recency-ticks" type="range" min="0" max="{len(recency_windows) - 1}" value="1" step="1" style="width: 100%; cursor: pointer; margin: 0;">
        <datalist id="recency-ticks">
            {tick_options_html}
        </datalist>
        <div style="display: flex; justify-content: space-between; font-size: 11px; color: #555; margin-top: 4px; margin-bottom: 10px;">
            {tick_labels_html}
        </div>

        <div style="border-top: 1px solid #e0e0e0; padding-top: 8px;">
            <div style="display: flex; align-items: center; gap: 4px; position: relative;">
                <input id="species-search" type="text" placeholder="Filter species..." autocomplete="off" style="
                    flex: 1; padding: 5px 24px 5px 8px; border: 1px solid #ccc;
                    border-radius: 6px; font-size: 12px; outline: none; box-sizing: border-box;
                ">
                <button id="species-clear" type="button" title="Clear filter" style="
                    display: none; position: absolute; right: 26px;
                    background: none; border: none; font-size: 14px; color: #666;
                    cursor: pointer; padding: 0 4px; line-height: 1;
                ">&times;</button>
                <button id="species-toggle" type="button" title="Show/hide species list" style="
                    background: #f1f3f4; border: none; border-radius: 6px;
                    padding: 5px 7px; font-size: 11px; cursor: pointer; color: #202124;
                ">&#9662;</button>
            </div>
            <div id="species-status" style="font-size: 11px; color: #1a73e8; margin-top: 4px; display: none; font-weight: 600;"></div>
            <div id="species-list" style="
                display: none; max-height: 160px; overflow-y: auto;
                border: 1px solid #e0e0e0; border-radius: 6px; margin-top: 6px; background: #fff;
            "></div>
        </div>
    </div>

    <script>
    (function() {{
        const datasets = {datasets_json};
        const windowLabels = {labels_json};
        const windowKeys = {keys_json};
        let currentMode = "targets";
        let currentIdx = 1;
        let selectedSpecies = null;
        let listOpen = false;

        function initControls() {{
            const mapObj = window["{map_js_name}"];
            if (!mapObj) {{
                setTimeout(initControls, 50);
                return;
            }}

            const activeLayer = L.layerGroup().addTo(mapObj);
            const btnTargets = document.getElementById("mode-targets");
            const btnAll = document.getElementById("mode-all");
            const searchInput = document.getElementById("species-search");
            const clearBtn = document.getElementById("species-clear");
            const toggleBtn = document.getElementById("species-toggle");
            const speciesListEl = document.getElementById("species-list");
            const speciesStatusEl = document.getElementById("species-status");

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

            function getCurrentMarkers() {{
                const key = windowKeys[currentIdx];
                return (datasets[currentMode] && datasets[currentMode][key]) || [];
            }}

            function getAvailableSpecies() {{
                const spSet = new Set();
                getCurrentMarkers().forEach(m => {{
                    (m.species || []).forEach(sp => spSet.add(sp));
                }});
                return Array.from(spSet).sort((a, b) => a.localeCompare(b));
            }}

            function renderSpeciesList() {{
                const query = searchInput.value.trim().toLowerCase();
                const allSp = getAvailableSpecies();
                const filtered = query ? allSp.filter(sp => sp.toLowerCase().includes(query)) : allSp;

                speciesListEl.innerHTML = "";
                if (filtered.length === 0) {{
                    const empty = document.createElement("div");
                    empty.style.padding = "6px 8px";
                    empty.style.fontSize = "12px";
                    empty.style.color = "#777";
                    empty.textContent = "No matching species";
                    speciesListEl.appendChild(empty);
                    return;
                }}

                filtered.forEach(sp => {{
                    const item = document.createElement("div");
                    item.className = "species-list-item" + (sp === selectedSpecies ? " active" : "");
                    item.textContent = sp;
                    item.addEventListener("click", function() {{
                        setSelectedSpecies(sp);
                    }});
                    speciesListEl.appendChild(item);
                }});
            }}

            function setListOpen(open) {{
                listOpen = open;
                speciesListEl.style.display = listOpen ? "block" : "none";
                toggleBtn.innerHTML = listOpen ? "&#9652;" : "&#9662;";
                if (listOpen) {{
                    renderSpeciesList();
                }}
            }}

            function setSelectedSpecies(sp) {{
                selectedSpecies = sp;
                if (sp) {{
                    searchInput.value = sp;
                    clearBtn.style.display = "block";
                    speciesStatusEl.style.display = "block";
                    speciesStatusEl.textContent = "Showing: " + sp;
                    setListOpen(false);
                }} else {{
                    searchInput.value = "";
                    clearBtn.style.display = "none";
                    speciesStatusEl.style.display = "none";
                    speciesStatusEl.textContent = "";
                }}
                renderMap();
                if (listOpen) {{
                    renderSpeciesList();
                }}
            }}

            function renderMap() {{
                document.getElementById("recency-label").textContent = windowLabels[currentIdx];
                activeLayer.clearLayers();
                const markerColor = currentMode === "targets" ? "#d93005" : "#1a73e8";
                let markers = getCurrentMarkers();

                if (selectedSpecies) {{
                    markers = markers.filter(m => (m.species || []).includes(selectedSpecies));
                }}

                markers.forEach(m => {{
                    const radius = selectedSpecies ? 7 : m.radius;
                    L.circleMarker([m.lat, m.lng], {{
                        radius: radius,
                        color: markerColor,
                        fill: true,
                        fillColor: markerColor,
                        fillOpacity: 0.85
                    }})
                    .bindPopup(m.popup, {{ maxWidth: 280 }})
                    .addTo(activeLayer);
                }});

                if (selectedSpecies) {{
                    speciesStatusEl.textContent = `Showing: ${{selectedSpecies}} (${{markers.length}} site${{markers.length === 1 ? "" : "s"}})`;
                }}
            }}

            // Make species names inside popups clickable
            mapObj.on("popupopen", function(e) {{
                const popupEl = e.popup.getElement();
                if (!popupEl) return;
                const items = popupEl.querySelectorAll(".species-popup-item");
                items.forEach(li => {{
                    li.addEventListener("click", function(ev) {{
                        ev.stopPropagation();
                        const sp = this.getAttribute("data-species");
                        if (sp) {{
                            setSelectedSpecies(sp);
                            mapObj.closePopup();
                        }}
                    }});
                }});
            }});

            L.DomEvent.disableClickPropagation(document.getElementById("recency-control"));
            L.DomEvent.disableScrollPropagation(speciesListEl);
            const switcher = document.getElementById("region-switcher");
            if (switcher) {{
                L.DomEvent.disableClickPropagation(switcher);
            }}

            btnTargets.addEventListener("click", function() {{
                currentMode = "targets";
                updateToggleStyles();
                renderMap();
                if (listOpen) renderSpeciesList();
            }});
            btnAll.addEventListener("click", function() {{
                currentMode = "all";
                updateToggleStyles();
                renderMap();
                if (listOpen) renderSpeciesList();
            }});
            document.getElementById("recency-slider").addEventListener("input", function(e) {{
                currentIdx = parseInt(e.target.value, 10);
                renderMap();
                if (listOpen) renderSpeciesList();
            }});

            searchInput.addEventListener("focus", function() {{
                setListOpen(true);
            }});
            searchInput.addEventListener("input", function() {{
                clearBtn.style.display = searchInput.value ? "block" : "none";
                if (!searchInput.value.trim() && selectedSpecies) {{
                    selectedSpecies = null;
                    speciesStatusEl.style.display = "none";
                    renderMap();
                }}
                setListOpen(true);
            }});
            clearBtn.addEventListener("click", function() {{
                setSelectedSpecies(null);
                searchInput.focus();
            }});
            toggleBtn.addEventListener("click", function() {{
                setListOpen(!listOpen);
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
      all_sightings["obsDt"] = pd.to_datetime(
          all_sightings["obsDt"], format="mixed"
      )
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
