"""Turn trial results into pass^k numbers and a readable report."""
import json
from collections import defaultdict
from math import comb
from pathlib import Path


def pass_hat_k(passes: int, n: int, k: int) -> float:
    """tau bench pass^k for one task: chance that k trials drawn from n all passed."""
    if n < k:
        raise ValueError(f"need at least k={k} trials, got {n}")
    return comb(passes, k) / comb(n, k)


def summarize(trials: list[dict], k: int) -> dict:
    by_task: dict[str, list[dict]] = defaultdict(list)
    for t in trials:
        by_task[t["task_id"]].append(t)

    rows = []
    for tid, ts in sorted(by_task.items()):
        n, c = len(ts), sum(t["grade"]["passed"] for t in ts)
        rows.append({"task_id": tid, "tags": ts[0]["tags"], "n": n, "passes": c, "pass_1": c / n, "pass_k": pass_hat_k(c, n, k)})

    def avg(xs):
        xs = list(xs)
        return sum(xs) / len(xs) if xs else 0.0

    tags: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        for tag in r["tags"]:
            tags[tag].append(r)
    by_tag = {tag: {"tasks": len(rs), "pass_1": round(avg(r["pass_1"] for r in rs), 3), f"pass^{k}": round(avg(r["pass_k"] for r in rs), 3)} for tag, rs in sorted(tags.items())}

    failures = [
        {
            "task_id": t["task_id"],
            "trial": t["trial"],
            "db_diff": t["grade"]["db_diff"],
            "escalation_ok": t["grade"]["escalation_ok"],
            "failed_assertions": [a for a in t["grade"]["assertions"] if not a.get("pass")],
            "error": t.get("error"),
            "file": t.get("file"),
        }
        for t in trials
        if not t["grade"]["passed"]
    ]
    return {
        "summary": {
            "tasks": len(rows),
            "k": k,
            "trials": len(trials),
            "pass_1": avg(r["pass_1"] for r in rows),
            "pass_k": avg(r["pass_k"] for r in rows),
            "avg_turns": avg(t["turns"] for t in trials),
            "avg_seconds": avg(t["seconds"] for t in trials),
            "avg_cost_usd": avg(t["cost_usd"] for t in trials),
            "total_cost_usd": sum(t["cost_usd"] for t in trials),
            "errors": sum(1 for t in trials if t.get("error")),
        },
        "by_tag": by_tag,
        "tasks": rows,
        "failures": failures,
    }


def to_markdown(rep: dict, meta: dict) -> str:
    s, k = rep["summary"], rep["summary"]["k"]
    lines = [
        f"# Eval report: {meta.get('run_id')}",
        "",
        f"Agent model `{meta.get('agent_model')}` · user model `{meta.get('user_model')}` · judge `{meta.get('judge_model')}` · rules `{meta.get('rules')}`",
        "",
        f"**{s['tasks']} tasks x {k} trials.** pass^1 **{s['pass_1']:.1%}** · pass^{k} **{s['pass_k']:.1%}**",
        f"Avg {s['avg_turns']:.1f} customer turns, {s['avg_seconds']:.1f}s, ${s['avg_cost_usd']:.4f} per conversation. Total ${s['total_cost_usd']:.2f}. Errors: {s['errors']}.",
        "",
        "## By tag",
        "",
        f"| Tag | Tasks | pass^1 | pass^{k} |",
        "| --- | --- | --- | --- |",
    ]
    for tag, v in rep["by_tag"].items():
        lines.append(f"| {tag} | {v['tasks']} | {v['pass_1']:.0%} | {v[f'pass^{k}']:.0%} |")
    lines += ["", "## By task", "", "| Task | Passes | pass^k |", "| --- | --- | --- |"]
    for r in rep["tasks"]:
        lines.append(f"| {r['task_id']} | {r['passes']}/{r['n']} | {r['pass_k']:.0%} |")
    lines += ["", f"## Failures ({len(rep['failures'])})", ""]
    for f in rep["failures"]:
        lines.append(f"### {f['task_id']} (trial {f['trial']})")
        if f["error"]:
            lines.append(f"- error: `{f['error']}`")
        if f["db_diff"]:
            lines.append(f"- database diff: `{json.dumps(f['db_diff'])}`")
        if not f["escalation_ok"]:
            lines.append("- escalation did not match the task")
        for a in f["failed_assertions"]:
            lines.append(f"- failed: {a.get('assertion')} ({a.get('reason')})")
        lines.append(f"- transcript: `{f['file']}`")
        lines.append("")
    lines += ["## Failure buckets (fill in by hand)", "", "| Bucket | Count | Example | Fix |", "| --- | --- | --- | --- |", "| | | | |"]
    return "\n".join(lines)


def write_report(run_dir: Path, trials: list[dict], k: int, meta: dict) -> dict:
    rep = summarize(trials, k)
    rep["meta"] = meta
    (run_dir / "report.json").write_text(json.dumps(rep, indent=2))
    (run_dir / "report.md").write_text(to_markdown(rep, meta))
    return rep
