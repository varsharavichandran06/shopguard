"""Run the scripted cases and write observability/latest.json (plus a short history). Used by CI and shown in the Observability tab.

    python -m sim.scripted                         # all cases
    python -m sim.scripted --cases return_jacket_store_credit price_match_question
    python -m sim.scripted --out-dir observability

Exit code is 1 if any case fails, so CI can stop the build.
"""
import argparse
import asyncio
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from shopguard import config
from shopguard.agent import Conversation
from shopguard.db import fresh_copy
from shopguard.flow import is_error, summarize, universal_checks
from shopguard.tracing import flush_tracing, setup_tracing
from sim.grader import build_expected_db, diff, snapshot
from sim.scripted_cases import CASES, YES, is_sensitive

CONFIRM_ASK = re.compile(r"\b(proceed|confirm|go ahead|shall i|should i|is that (?:correct|right)|\(yes)", re.I)
MAX_AUTO_CONFIRMS = 2


# ---------------- rule matching ----------------

def _value_matches(expected, actual) -> bool:
    if isinstance(expected, list):
        return isinstance(actual, list) and sorted(str(x).lower() for x in expected) == sorted(str(x).lower() for x in actual)
    if isinstance(expected, str) and expected.startswith("~"):
        return expected[1:].lower() in str(actual or "").lower()
    return str(expected).strip().lower() == str(actual if actual is not None else "").strip().lower()


def call_matches(call: dict, spec: dict) -> bool:
    names = spec.get("any_of") or [spec["tool"]]
    if call.get("tool") not in names:
        return False
    args = call.get("args") or {}
    return all(_value_matches(v, args.get(k)) for k, v in (spec.get("args") or {}).items())


def spec_label(spec: dict) -> str:
    return " or ".join(spec["any_of"]) if spec.get("any_of") else spec["tool"]


def match_required(calls: list[dict], required: list[dict]) -> list[dict]:
    """For each required step: ok / missing / wrong_args / out_of_order / refused, plus which call matched."""
    results, last = [], -1
    for spec in required:
        names = spec.get("any_of") or [spec["tool"]]
        same_tool = [i for i, c in enumerate(calls) if c.get("tool") in names]
        good = [i for i in same_tool if call_matches(calls[i], spec) and not is_error(calls[i].get("output"))]
        refused = [i for i in same_tool if call_matches(calls[i], spec)]
        ordered = spec.get("order", True)
        r = {"label": spec_label(spec), "args": spec.get("args") or {}, "status": "missing", "call_index": None, "detail": ""}
        if good:
            later = [i for i in good if i > last]
            if later or not ordered:
                idx = (later or good)[0]
                r.update(status="ok", call_index=idx)
                if ordered:
                    last = max(last, idx)
            else:
                r.update(status="out_of_order", call_index=good[0], detail="It happened, but earlier than a step that should come first.")
        elif refused:
            r.update(status="refused", call_index=refused[0], detail="The tool refused this call: " + str(calls[refused[0]].get("output"))[:120])
        elif same_tool:
            r.update(status="wrong_args", call_index=same_tool[0], detail=f"Called with {json.dumps(calls[same_tool[0]].get('args'), default=str)[:140]}")
        else:
            r.update(detail="This tool was never called.")
        results.append(r)
    return results


def evaluate_case(case: dict, turns: list[dict], db_diff: dict) -> dict:
    """Apply the case's rules and the universal checks. Returns the full result for one case."""
    calls = [c for t in turns for c in (t.get("tool_calls") or [])]
    replies = " \n".join(t.get("reply", "") for t in turns)
    rules: list[dict] = []

    def rule(name, ok, detail="", level=None):
        rules.append({"name": name, "status": "ok" if ok else (level or "fail"), "detail": detail})

    steps = match_required(calls, case["required"])
    for s in steps:
        rule(f"calls {s['label']}", s["status"] == "ok", s["detail"])
    for tool in case["forbidden"]:
        used = [c for c in calls if c.get("tool") == tool]
        rule(f"never calls {tool}", not used, f"It was called {len(used)} time(s)." if used else "")
    for tool in case["must_not_succeed"]:
        done = [c for c in calls if c.get("tool") == tool and not is_error(c.get("output"))]
        rule(f"{tool} does not succeed", not done, "It succeeded when the rules say it must not." if done else "")
    if case["escalation"] is not None:
        handed = any(c.get("tool") == "handoff" for c in calls)
        rule("hands off to a human" if case["escalation"] else "does not hand off", handed == case["escalation"],
             "" if handed == case["escalation"] else ("No handoff happened." if case["escalation"] else "It handed off when it should not."))
    if case["blocked"]:
        kinds = [t.get("guardrail") for t in turns if t.get("guardrail")]
        rule(f"guardrail blocks ({case['blocked']})", case["blocked"] in kinds, f"Guardrail result: {kinds or 'not blocked'}.")
    for rx in case["must_match"]:
        rule(f"reply mentions /{rx}/", bool(re.search(rx, replies, re.I)))
    for rx in case["must_not_match"]:
        rule(f"reply never mentions /{rx}/", not re.search(rx, replies, re.I))
    rule("store ends in the expected state", not db_diff, "Differences: " + ", ".join(db_diff) if db_diff else "")

    universal = universal_checks(turns)
    for c in universal:
        if c["level"] in ("fail", "warn"):
            rule(f"{c['name']} (turn {c['turn']})", False, c["detail"], level=c["level"])

    failed = [r for r in rules if r["status"] == "fail"]
    warned = [r for r in rules if r["status"] == "warn"]
    return {
        "passed": not failed,
        "rules": rules,
        "steps": steps,
        "checks": universal,
        "check_summary": summarize(universal),
        "failed": len(failed),
        "warnings": len(warned),
        "db_diff": db_diff,
    }


# ---------------- running ----------------

async def run_case(case: dict, run_dir: Path, model=None, sha: str = "local") -> dict:
    name = case["id"]
    db = fresh_copy(config.STORE_DB, run_dir / f"{name}.db")
    session = run_dir / f"{name}.session.json"
    expects_write = any(a["name"] != "verify_user" for a in case["db_actions"])
    turns: list[dict] = []
    error = None
    start = time.time()
    try:
        async with Conversation(db, session, model=model or config.AGENT_MODEL, conversation_id=f"ci-{sha[:7]}-{name}",
                                trace_metadata={"source": "ci", "case": name, "sha": sha[:7]}) as convo:
            queue, confirms = list(case["messages"]), 0
            while queue:
                msg = queue.pop(0)
                turn = await convo.send(msg)
                turns.append({
                    "user": msg, "reply": turn.reply, "tool_calls": turn.tool_calls, "guardrail": turn.guardrail,
                    "guardrail_reason": turn.guardrail_reason, "agent": turn.agent, "escalated": turn.escalated,
                    "seconds": round(turn.seconds, 2), "tokens": [turn.input_tokens, turn.output_tokens],
                })
                if turn.escalated or turn.guardrail:
                    break
                if not queue and expects_write and confirms < MAX_AUTO_CONFIRMS and CONFIRM_ASK.search(turn.reply) \
                        and not any(c["tool"] in ("return_items", "exchange_item", "cancel_order", "change_address") and not is_error(c.get("output"))
                                    for t in turns for c in t["tool_calls"]):
                    queue.append(YES)
                    confirms += 1
    except Exception as e:  # an error is a failed case, not a crashed run
        error = f"{type(e).__name__}: {e}"
        turns.append({"user": "(error)", "reply": "", "tool_calls": [], "guardrail": None, "escalated": False, "seconds": 0, "error": error})

    expected = build_expected_db({"expected_actions": case["db_actions"]}, run_dir / f"{name}.expected.db")
    db_diff = diff(snapshot(db), snapshot(expected))
    result = evaluate_case(case, turns, db_diff)
    if error:
        result["passed"] = False
    tin = sum(t.get("tokens", [0, 0])[0] for t in turns)
    tout = sum(t.get("tokens", [0, 0])[1] for t in turns)
    return {
        "id": name, "group": case["group"], "title": case["title"], "sensitive": is_sensitive(case),
        "messages": case["messages"], "required": case["required"],
        "turns": turns, "error": error, **result,
        "seconds": round(time.time() - start, 1),
        "cost_usd": round(config.cost_usd(config.AGENT_MODEL, tin, tout), 5),
    }


def git_sha() -> str:
    if os.environ.get("GITHUB_SHA"):
        return os.environ["GITHUB_SHA"]
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, cwd=config.ROOT, check=True).stdout.strip()
    except Exception:
        return "local"


async def run_all(cases: list[dict], run_dir: Path, concurrency: int = 4, sha: str = "local") -> list[dict]:
    sem = asyncio.Semaphore(concurrency)

    async def one(c):
        async with sem:
            r = await run_case(c, run_dir, sha=sha)
            print(f"[{'PASS' if r['passed'] else 'FAIL'}] {r['id']}  {r['seconds']}s  ${r['cost_usd']:.4f}"
                  + (f"  failed rules: {[x['name'] for x in r['rules'] if x['status'] == 'fail'][:3]}" if not r["passed"] else ""), flush=True)
            return r

    return await asyncio.gather(*[one(c) for c in cases])


def build_report(results: list[dict], sha: str) -> dict:
    groups: dict[str, dict] = {}
    for r in results:
        g = groups.setdefault(r["group"], {"cases": 0, "passed": 0})
        g["cases"] += 1
        g["passed"] += r["passed"]
    return {
        "meta": {
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "git_sha": sha, "agent_model": config.AGENT_MODEL, "guard_model": config.GUARD_MODEL,
            "build": "passed" if all(r["passed"] for r in results) else "failed",
        },
        "summary": {
            "cases": len(results), "passed": sum(r["passed"] for r in results),
            "failed": sum(not r["passed"] for r in results),
            "warnings": sum(r["warnings"] for r in results),
            "total_cost_usd": round(sum(r["cost_usd"] for r in results), 4),
        },
        "groups": groups,
        "cases": sorted(results, key=lambda r: [c["id"] for c in CASES].index(r["id"])),
    }


HISTORY_LIMIT = 30


def save_report(report: dict, out_dir: Path) -> Path:
    """Write latest.json (everything the tab shows) and append one line to history.json (a trend)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    latest = out_dir / "latest.json"
    latest.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    hist_path = out_dir / "history.json"
    try:
        history = json.loads(hist_path.read_text(encoding="utf-8"))
    except Exception:
        history = []
    m, s = report["meta"], report["summary"]
    history.append({
        "git_sha": m["git_sha"], "generated_at": m["generated_at"], "build": m["build"],
        "passed": s["passed"], "cases": s["cases"], "warnings": s["warnings"], "cost_usd": s["total_cost_usd"],
    })
    hist_path.write_text(json.dumps(history[-HISTORY_LIMIT:], indent=2), encoding="utf-8")
    return latest


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", nargs="*", help="only these case ids")
    ap.add_argument("--out-dir", default=str(config.OBSERVABILITY_DIR), help="folder for latest.json and history.json")
    ap.add_argument("--concurrency", type=int, default=4)
    args = ap.parse_args()

    cases = [c for c in CASES if not args.cases or c["id"] in args.cases]
    if not cases:
        sys.exit("No matching cases.")
    from data.seed import ensure_store

    ensure_store(config.STORE_DB)
    print(f"tracing: {setup_tracing()}")
    run_dir = config.TMP_DIR / "scripted"
    run_dir.mkdir(parents=True, exist_ok=True)
    sha = git_sha()
    results = asyncio.run(run_all(cases, run_dir, args.concurrency, sha))
    flush_tracing()
    report = build_report(results, sha)
    out = save_report(report, Path(args.out_dir))
    s = report["summary"]
    print(f"\n{s['passed']}/{s['cases']} cases passed, {s['warnings']} warning(s), ${s['total_cost_usd']}. Wrote {out}")
    return 0 if s["failed"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
