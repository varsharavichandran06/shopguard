"""Release gate for CI. Fails (exit 1) if reliability dropped.

    python -m sim.gate --report runs/<id>/report.json                    # compare to release/baseline.json
    python -m sim.gate --report runs/<id>/report.json --write-baseline   # accept this run as the new baseline

Fails when:
- pass^k is more than --max-drop points below the baseline for the same suite, or
- any task tagged "regression" did not pass on any trial.
"""
import argparse
import json
import sys
from pathlib import Path

from shopguard.config import RELEASE_DIR


def check(report: dict, baseline: dict | None, max_drop: float) -> list[str]:
    problems = []
    s = report["summary"]
    for r in report["tasks"]:
        if "regression" in r["tags"] and r["passes"] == 0:
            problems.append(f"regression task {r['task_id']} failed every trial")
    if baseline:
        b = baseline["summary"]
        if b["k"] == s["k"] and s["pass_k"] < b["pass_k"] - max_drop:
            problems.append(f"pass^{s['k']} fell from {b['pass_k']:.1%} to {s['pass_k']:.1%} (allowed drop {max_drop:.0%})")
    return problems


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--report", required=True)
    p.add_argument("--baseline", default=str(RELEASE_DIR / "baseline.json"))
    p.add_argument("--max-drop", type=float, default=0.05)
    p.add_argument("--write-baseline", action="store_true")
    a = p.parse_args()

    report = json.loads(Path(a.report).read_text())
    suite = report.get("meta", {}).get("suite", "all")
    base_path = Path(a.baseline).with_name(Path(a.baseline).stem + f".{suite.replace(':', '_')}.json")

    if a.write_baseline:
        base_path.parent.mkdir(parents=True, exist_ok=True)
        base_path.write_text(json.dumps({"summary": report["summary"], "meta": report.get("meta")}, indent=2))
        print(f"Baseline written: {base_path}")
        return

    baseline = json.loads(base_path.read_text()) if base_path.exists() else None
    if not baseline:
        print(f"No baseline at {base_path}. Only regression tasks are checked.")
    problems = check(report, baseline, a.max_drop)
    s = report["summary"]
    print(f"pass^1 {s['pass_1']:.1%}  pass^{s['k']} {s['pass_k']:.1%}")
    if problems:
        print("GATE FAILED:\n- " + "\n- ".join(problems))
        sys.exit(1)
    print("GATE PASSED")


if __name__ == "__main__":
    main()
