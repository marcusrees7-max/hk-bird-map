import io
import json
import time
import pandas as pd
import requests

from config import (
    LOCATIONS,
    fetch_github_file,
    get_github_sha,
    require_env,
    upsert_github_file,
)

STATE_REPO_PATH = "data/fetch_state.json"


def _load_fetch_state(
    gh_headers: dict, github_token: str
) -> tuple[dict[str, str], str | None]:
    state_bytes, state_sha = fetch_github_file(
        STATE_REPO_PATH, gh_headers, github_token
    )
    if not state_bytes:
        return {}, state_sha
    try:
        return json.loads(state_bytes.decode("utf-8")), state_sha
    except json.JSONDecodeError:
        return {}, state_sha


def _save_fetch_state(
    state: dict[str, str], state_sha: str | None, gh_headers: dict
) -> str | None:
    payload = json.dumps(state, indent=2, sort_keys=True).encode("utf-8")
    upsert_github_file(
        path=STATE_REPO_PATH,
        raw_bytes=payload,
        message="Update fetch state",
        gh_headers=gh_headers,
        sha=state_sha,
    )
    return get_github_sha(STATE_REPO_PATH, gh_headers)


def update_location_sightings(
    loc: dict,
    ebird_headers: dict,
    gh_headers: dict,
    github_token: str,
    fetch_state: dict[str, str],
) -> None:
    sightings_bytes, sightings_sha = fetch_github_file(
        loc["output_csv"], gh_headers, github_token
    )

    if sightings_bytes:
        sightings_df = pd.read_csv(io.BytesIO(sightings_bytes))
        sightings_df["obsDt"] = pd.to_datetime(
            sightings_df["obsDt"], format="mixed"
        )
    else:
        sightings_df = pd.DataFrame()

    now_utc = pd.Timestamp.now(tz="UTC")
    last_run_iso = fetch_state.get(loc["slug"])

    if not sightings_df.empty and last_run_iso:
        last_run_utc = pd.Timestamp(last_run_iso)
        days_since_run = (now_utc - last_run_utc).total_seconds() / 86400
        days_back = min(30, max(30, int(days_since_run) + 1))
    else:
        days_back = 30

    params = {"back": days_back, "includeProvisional": True}
    recent_url = f"https://api.ebird.org/v2/data/obs/{loc['region_code']}/recent"
    recent_response = requests.get(
        recent_url, headers=ebird_headers, params=params, timeout=30
    )
    recent_response.raise_for_status()
    recent_json = recent_response.json()

    if recent_json:
        recent_df = pd.DataFrame(recent_json)
        unique_codes = list(recent_df["speciesCode"].unique())
    else:
        unique_codes = []

    sightings: list[dict] = []
    for i, sc in enumerate(unique_codes, start=1):
        sc_url = f"{recent_url}/{sc}"
        sc_response = requests.get(
            sc_url, headers=ebird_headers, params=params, timeout=30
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
    print(
        f"Updated {loc['output_csv']} ({len(sightings_df)} rows, back={days_back})."
    )

    # Only record success after the CSV commit succeeds
    fetch_state[loc["slug"]] = now_utc.isoformat()


def main() -> None:
    ebird_api_key = require_env("EBIRD_API_KEY")
    github_token = require_env("GITHUB_TOKEN")

    ebird_headers = {"X-eBirdApiToken": ebird_api_key}
    gh_headers = {
        "Authorization": f"Bearer {github_token}",
        "Accept": "application/vnd.github+json",
    }

    fetch_state, state_sha = _load_fetch_state(gh_headers, github_token)

    for loc in LOCATIONS:
        print(f"--- Updating sightings for {loc['name']} ---")
        update_location_sightings(
            loc=loc,
            ebird_headers=ebird_headers,
            gh_headers=gh_headers,
            github_token=github_token,
            fetch_state=fetch_state,
        )
        state_sha = _save_fetch_state(fetch_state, state_sha, gh_headers)


if __name__ == "__main__":
    main()
