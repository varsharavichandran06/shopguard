"""Build history.json for the observability-data branch: the previous history plus one line for this run.

    python .github/scripts/publish_history.py <latest.json> <previous-history.json> <out history.json>

The previous file may not exist (first run). Keeps the last 30 runs.
"""
import json
import sys
from pathlib import Path

LIMIT = 30


def main(latest_path: str, previous_path: str, out_path: str) -> None:
    latest = json.loads(Path(latest_path).read_text(encoding="utf-8"))
    prev = Path(previous_path)
    try:
        history = json.loads(prev.read_text(encoding="utf-8")) if prev.exists() else []
    except Exception:
        history = []
    m, s = latest["meta"], latest["summary"]
    history.append({
        "git_sha": m["git_sha"], "generated_at": m["generated_at"], "build": m["build"],
        "passed": s["passed"], "cases": s["cases"], "warnings": s["warnings"], "cost_usd": s["total_cost_usd"],
    })
    Path(out_path).write_text(json.dumps(history[-LIMIT:], indent=2), encoding="utf-8")


if __name__ == "__main__":
    main(*sys.argv[1:4])
