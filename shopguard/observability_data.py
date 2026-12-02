"""Where the Observability tab gets its data.

CI publishes latest.json and history.json to the `observability-data` branch on GitHub. The app downloads them
over HTTPS, so the live app shows new results without a redeploy. A local file (written by
`python -m sim.scripted`) is also read, and whichever result is newer wins. Standard library only.
"""
import json
import time
import urllib.request
from pathlib import Path

Result = tuple[dict | None, list]


def read_local(directory: str | Path) -> Result:
    d = Path(directory)
    try:
        report = json.loads((d / "latest.json").read_text(encoding="utf-8"))
    except Exception:
        return None, []
    try:
        history = json.loads((d / "history.json").read_text(encoding="utf-8"))
    except Exception:
        history = []
    return report, history


def fetch_remote(base_url: str, timeout: float = 5.0) -> Result:
    """Download latest.json and history.json from base_url. Returns (None, []) on any failure."""
    if not base_url:
        return None, []
    stamp = int(time.time() // 60)  # a new URL each minute, so GitHub's raw file cache is skipped

    def get(name: str):
        req = urllib.request.Request(f"{base_url.rstrip('/')}/{name}?t={stamp}", headers={"User-Agent": "shopguard-app"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (fixed https URL from config)
            return json.loads(resp.read().decode("utf-8"))

    try:
        report = get("latest.json")
    except Exception:
        return None, []
    try:
        history = get("history.json")
    except Exception:
        history = []
    return report, history


def pick_newest(local: Result, remote: Result) -> tuple[dict | None, list, str]:
    """The most recently generated result, its history, and where it came from ("GitHub" or "local file")."""
    options = [(r[0], r[1], name) for r, name in ((local, "local file"), (remote, "GitHub")) if r[0]]
    if not options:
        return None, [], ""
    return max(options, key=lambda o: o[0].get("meta", {}).get("generated_at", ""))
