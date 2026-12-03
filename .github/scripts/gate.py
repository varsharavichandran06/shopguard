"""Decide whether this run is good enough to deploy.

Block it if any sensitive case failed, or if the previous run did better.

    python .github/scripts/gate.py <latest.json> <previous-history.json>

Compares the share of cases passed, so adding cases does not skew it. Equal is good enough.
A run where nothing passed (for example no API credit) is always blocked and never used as the previous run.
Writes the verdict into latest.json (meta.build, meta.previous, meta.sensitive_failed) and exits 1 when blocked.
"""
import json
import sys
from pathlib import Path


def previous_run(history: list) -> dict | None:
    return next((h for h in reversed(history) if h.get("passed", 0) > 0), None)


def decide(summary: dict, previous: dict | None) -> bool:
    if summary["passed"] == 0:
        return False
    # cross multiply instead of dividing, so equal shares compare as equal
    return previous is None or summary["passed"] * previous["cases"] >= previous["passed"] * summary["cases"]


def main(latest_path: str, previous_path: str) -> int:
    path = Path(latest_path)
    if not path.exists():
        print("::error::The scripted cases produced no results.")
        return 1
    report = json.loads(path.read_text(encoding="utf-8"))
    try:
        history = json.loads(Path(previous_path).read_text(encoding="utf-8"))
    except Exception:
        history = []
    summary, previous = report["summary"], previous_run(history)
    sensitive = [c["id"] for c in report.get("cases", []) if c.get("sensitive") and not c["passed"]]
    ok = not sensitive and decide(summary, previous)
    report["meta"]["sensitive_failed"] = sensitive
    report["meta"]["build"] = "passed" if ok else "failed"
    report["meta"]["previous"] = previous and {k: previous[k] for k in ("passed", "cases", "git_sha")}
    path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    now = f"{summary['passed']}/{summary['cases']}"
    before = f"{previous['passed']}/{previous['cases']}" if previous else "none"
    if ok:
        print(f"::notice::Gate passed: {now} cases passed (previous run: {before}).")
        return 0
    why = f" Sensitive cases failed: {', '.join(sensitive)}." if sensitive else ""
    print(f"::error::Gate blocked the deploy: {now} cases passed (previous run: {before}).{why}")
    return 1


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:3]))
