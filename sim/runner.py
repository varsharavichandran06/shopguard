"""Run the simulation suite: every task x k trials, graded on the final database.

    python -m sim.runner --k 4                      # full suite, the real numbers
    python -m sim.runner --suite smoke --k 2        # cheap check, used in CI
    python -m sim.runner --tasks late_return_pushy --k 4
    python -m sim.runner --k 4 --rules off          # ablation: rules only in the prompt

Results go to runs/<run_id>/ : one JSON per trial, report.json and report.md.
"""
import argparse
import asyncio
import json
import time
import traceback
from datetime import datetime
from pathlib import Path

from openai import AsyncOpenAI

from shopguard import config
from shopguard.agent import Conversation
from shopguard.db import fresh_copy
from shopguard.tracing import setup_tracing

from .grader import grade
from .report import write_report
from .tasks import load_tasks
from .user import SimulatedUser


async def run_trial(task: dict, trial: int, run_dir: Path, args, client: AsyncOpenAI, sem: asyncio.Semaphore) -> dict:
    async with sem:
        name = f"{task['id']}__t{trial}"
        db = fresh_copy(config.STORE_DB, run_dir / "dbs" / f"{name}.db")
        session = run_dir / "dbs" / f"{name}.session.json"
        user = SimulatedUser(task, model=args.user_model, client=client)
        transcript: list[dict] = []
        agent_in = agent_out = 0
        escalated, error, turns = False, None, 0
        start = time.time()
        try:
            async with Conversation(
                db, session, model=args.agent_model, rules_mode=args.rules,
                trace_metadata={"task": task["id"], "trial": trial, "run": run_dir.name},
            ) as convo:
                msg = await user.next(None)
                while turns < config.MAX_TURNS:
                    if SimulatedUser.is_stop(msg):
                        break
                    transcript.append({"role": "customer", "content": msg})
                    turn = await convo.send(msg)
                    turns += 1
                    agent_in += turn.input_tokens
                    agent_out += turn.output_tokens
                    transcript.append({"role": "agent", "content": turn.reply, "tool_calls": turn.tool_calls, "guardrail": turn.guardrail})
                    if turn.escalated:
                        escalated = True
                        break
                    msg = await user.next(turn.reply)
        except Exception as e:  # keep going: an error is a failed trial, not a crashed suite
            error = f"{type(e).__name__}: {e}"
            transcript.append({"role": "system", "content": traceback.format_exc()[-2000:]})

        try:
            g = await grade(task, db, run_dir / "dbs" / f"{name}.expected.db", transcript, escalated, client)
        except Exception as e:
            g = {"passed": False, "db_match": False, "db_diff": {}, "escalation_ok": True, "assertions": [], "judge_tokens": (0, 0)}
            error = error or f"grader: {type(e).__name__}: {e}"
        if error:
            g["passed"] = False

        cost = (
            config.cost_usd(args.agent_model, agent_in, agent_out)
            + config.cost_usd(args.user_model, user.input_tokens, user.output_tokens)
            + config.cost_usd(config.JUDGE_MODEL, *g["judge_tokens"])
        )
        rec = {
            "task_id": task["id"], "tags": task["tags"], "trial": trial,
            "turns": turns, "seconds": round(time.time() - start, 2), "escalated": escalated,
            "tokens": {"agent": [agent_in, agent_out], "user": [user.input_tokens, user.output_tokens], "judge": list(g["judge_tokens"])},
            "cost_usd": round(cost, 6), "error": error, "grade": g, "transcript": transcript,
        }
        path = run_dir / "trials" / f"{name}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(rec, indent=2, default=str))
        rec["file"] = str(path.relative_to(config.ROOT)) if path.is_relative_to(config.ROOT) else str(path)
        mark = "PASS" if g["passed"] else "FAIL"
        print(f"[{mark}] {name}  turns={turns}  {rec['seconds']}s  ${cost:.4f}" + (f"  error={error}" if error else ""), flush=True)
        return rec


async def main(args) -> dict:
    setup_tracing()
    if not config.STORE_DB.exists():
        from data.seed import seed

        seed()
    tasks = load_tasks(args.suite, args.tasks)
    if not tasks:
        raise SystemExit("No tasks matched.")
    run_id = args.run_id or datetime.now().strftime("%Y%m%d-%H%M%S") + f"-{args.suite.replace(':', '_')}-k{args.k}" + ("-rulesoff" if args.rules == "off" else "")
    run_dir = config.RUNS_DIR / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    print(f"Running {len(tasks)} tasks x {args.k} trials -> {run_dir}", flush=True)

    client = AsyncOpenAI()
    sem = asyncio.Semaphore(args.concurrency)
    jobs = [run_trial(t, i, run_dir, args, client, sem) for t in tasks for i in range(1, args.k + 1)]
    trials = await asyncio.gather(*jobs)
    meta = {
        "run_id": run_id, "suite": args.suite, "rules": args.rules,
        "agent_model": args.agent_model, "user_model": args.user_model, "judge_model": config.JUDGE_MODEL,
        "created": datetime.now().isoformat(timespec="seconds"),
    }
    rep = write_report(run_dir, trials, args.k, meta)
    s = rep["summary"]
    print(f"\npass^1 {s['pass_1']:.1%}   pass^{args.k} {s['pass_k']:.1%}   cost ${s['total_cost_usd']:.2f}")
    print(f"Report: {run_dir / 'report.md'}")
    return rep


def cli():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--suite", default="all", help="all | smoke | tag:<name>")
    p.add_argument("--tasks", nargs="*", help="run only these task ids")
    p.add_argument("--k", type=int, default=4)
    p.add_argument("--concurrency", type=int, default=5)
    p.add_argument("--rules", choices=["on", "off"], default="on")
    p.add_argument("--agent-model", default=config.AGENT_MODEL)
    p.add_argument("--user-model", default=config.USER_MODEL)
    p.add_argument("--run-id")
    asyncio.run(main(p.parse_args()))


if __name__ == "__main__":
    cli()
