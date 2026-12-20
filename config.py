from base64 import b64encode
import os
import requests

REPO_OWNER = "marcusrees7-max"
REPO_NAME = "hk-bird-map"
BRANCH = "main"

LIFE_LIST_REPO_PATH = "data/ebird_world_life_list.csv"
INDEX_REPO_PATH = "index.html"

OVERRIDES_REPO_PATH = "data/seen_overrides.txt"

LOCATIONS = [
    {
        "name": "Hong Kong",
        "slug": "hk",
        "region_code": "HK",
        "center": [22.3193, 114.1694],
        "zoom": 11,
        "output_html": "hk_sightings_map.html",
        "output_csv": "data/hk_sightings.csv",
    },
    {
        "name": "Hobart",
        "slug": "hobart",
        "region_code": "AU-TAS-HOB",
        "center": [-42.8821, 147.3272],
        "zoom": 11,
        "output_html": "hobart_sightings_map.html",
        "output_csv": "data/hobart_sightings.csv",
    },
    {
        "name": "Lord Howe Island",
        "slug": "lord_howe_island",
        "region_code": "AU-NSW-LHI",
        "center": [-31.5553, 159.0821],
        "zoom": 13,
        "output_html": "lord_howe_island_sightings_map.html",
        "output_csv": "data/lord_howe_island_sightings.csv",
    },
]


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
