import io
import time
import pandas as pd
import requests

from config import (
    LOCATIONS,
    fetch_github_file,
    require_env,
    upsert_github_file,
)


def fetch_region_sightings(
    loc: dict,
    ebird_headers: dict[str, str],
    gh_headers: dict[str, str],
    github_token: str,
) -> None:
  print(f"--- Fetching {loc['name']} ({loc['region_code']}) ---")

  sightings_bytes, sightings_sha = fetch_github_file(
      loc["output_csv"], gh_headers, github_token
  )

  if sightings_bytes:
    sightings_df = pd.read_csv(io.BytesIO(sightings_bytes))
    sightings_df["obsDt"] = pd.to_datetime(sightings_df["obsDt"], format="mixed")
    latest_sighting = sightings_df["obsDt"].max()
    days_since_run = max(
        1,
        pd.Timedelta(
            pd.Timestamp.now(tz="Asia/Hong_Kong").tz_localize(None) - latest_sighting
        ).days,
    )
    days_back = max(7, min(30, days_since_run))
  else:
    sightings_df = pd.DataFrame()
    days_back = 30

  recent_url = f"https://api.ebird.org/v2/data/obs/{loc['region_code']}/recent"
  recent_response = requests.get(
      recent_url, headers=ebird_headers, params={"back": days_back}, timeout=30
  )
  recent_response.raise_for_status()
  recent_json = recent_response.json()

  if recent_json:
    recent_df = pd.DataFrame(recent_json)
    unique_codes = list(recent_df["speciesCode"].unique())
  else:
    unique_codes = []

  sc_params = {"back": days_back, "includeProvisional": True}
  sightings: list[dict] = []
  for i, sc in enumerate(unique_codes, start=1):
    sc_url = f"{recent_url}/{sc}"
    sc_response = requests.get(
        sc_url, headers=ebird_headers, params=sc_params, timeout=30
    )
    sc_response.raise_for_status()
    sightings += sc_response.json()
    time.sleep(0.5)
    if i % 20 == 0:
      print(f"[{loc['slug']}] {i}/{len(unique_codes)} species queried")

  new_sightings_df = pd.DataFrame(sightings)

  frames = [
      df.drop(columns=["loc"], errors="ignore")
      for df in (sightings_df, new_sightings_df)
      if not df.empty
  ]

  if not frames:
    print(f"[{loc['slug']}] No sightings found.")
    return

  combined_df = pd.concat(frames, ignore_index=True)
  combined_df["obsDt"] = pd.to_datetime(combined_df["obsDt"], format="mixed")
  sightings_df = (
      combined_df.drop_duplicates(
          subset=["subId", "speciesCode", "obsDt", "lat", "lng"]
      )
      .sort_values("obsDt")
      .reset_index(drop=True)
  )

  export_df = sightings_df.copy()
  export_df["obsDt"] = export_df["obsDt"].dt.strftime("%Y-%m-%d %H:%M")
  sightings_csv_bytes = export_df.to_csv(index=False).encode("utf-8")

  upsert_github_file(
      path=loc["output_csv"],
      raw_bytes=sightings_csv_bytes,
      message=f"Update {loc['output_csv']}",
      gh_headers=gh_headers,
      sha=sightings_sha,
  )
  print(f"Updated {loc['output_csv']} ({len(sightings_df)} rows).")


def main() -> None:
  ebird_api_key = require_env("EBIRD_API_KEY")
  github_token = require_env("GITHUB_TOKEN")

  ebird_headers = {"X-eBirdApiToken": ebird_api_key}
  gh_headers = {
      "Authorization": f"Bearer {github_token}",
      "Accept": "application/vnd.github+json",
  }

  for loc in LOCATIONS:
    fetch_region_sightings(
        loc=loc,
        ebird_headers=ebird_headers,
        gh_headers=gh_headers,
        github_token=github_token,
    )


if __name__ == "__main__":
  main()
