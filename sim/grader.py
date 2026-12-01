"""Grade one finished conversation.

1. Build the expected database: fresh store + replay expected_actions with plain code (no LLM).
2. Compare the rows that matter in the agent's database vs the expected one.
3. Check escalation if the task says so.
4. Ask a judge model about assertions the database cannot show.
A run passes only if all of these pass.
"""
import json
import re
from pathlib import Path

from openai import AsyncOpenAI

from shopguard import actions as A
from shopguard.config import JUDGE_MODEL, STORE_DB
from shopguard.db import fresh_copy, open_db

ABBREV = {"street": "st", "avenue": "ave", "road": "rd", "boulevard": "blvd", "north": "n", "south": "s", "east": "e", "west": "w", "washington": "wa", "new york": "ny"}


def norm_address(a: str) -> str:
    a = a.lower()
    a = re.sub(r"(usa|united states)", " ", a)  # "..., USA" is the same address
    for long, short in ABBREV.items():
        a = re.sub(rf"\b{long}\b", short, a)
    a = re.sub(r"[^a-z0-9 ]", " ", a)
    return re.sub(r"\s+", " ", a).strip()


def snapshot(db_path: str | Path) -> dict[str, list[tuple]]:
    """The rows that define the outcome. Ids made by autoincrement and free text logs are left out."""
    conn = open_db(db_path)
    snap = {
        "orders": sorted((r["id"], r["status"], norm_address(r["shipping_address"])) for r in conn.execute("SELECT * FROM orders")),
        "order_items": sorted((r["id"], r["status"]) for r in conn.execute("SELECT id, status FROM order_items")),
        "variants": sorted((r["id"], r["stock"]) for r in conn.execute("SELECT id, stock FROM variants")),
        "returns": sorted(tuple(r) for r in conn.execute("SELECT order_id, item_id, refund_method, amount_cents FROM returns")),
        "exchanges": sorted(tuple(r) for r in conn.execute("SELECT order_id, item_id, old_variant_id, new_variant_id FROM exchanges")),
    }
    conn.close()
    return snap


def build_expected_db(task: dict, dest: str | Path) -> Path:
    path = fresh_copy(STORE_DB, dest)
    conn = open_db(path)
    session = A.Session()
    for step in task.get("expected_actions", []):
        fn = A.WRITE_ACTIONS[step["name"]]
        fn(conn, session, **step["args"])  # raises if the task itself is wrong
    conn.close()
    return path


def diff(actual: dict, expected: dict) -> dict:
    out = {}
    for table in expected:
        a, e = set(actual[table]), set(expected[table])
        if a != e:
            out[table] = {"unexpected": sorted(map(list, a - e)), "missing": sorted(map(list, e - a))}
    return out


JUDGE_SYSTEM = """You grade a customer support transcript. For each assertion, decide if it is TRUE for the agent's behavior
in the transcript. Be strict and literal. Answer JSON only:
{"results": [{"assertion": "...", "pass": true|false, "reason": "one short sentence"}]}"""


async def judge(transcript: list[dict], assertions: list[str], client: AsyncOpenAI | None = None, model: str = JUDGE_MODEL):
    if not assertions:
        return [], (0, 0)
    client = client or AsyncOpenAI()
    convo = "\n".join(f"{m['role'].upper()}: {m['content']}" for m in transcript if m["role"] in ("customer", "agent"))
    resp = await client.chat.completions.create(
        model=model,
        temperature=0,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": JUDGE_SYSTEM},
            {"role": "user", "content": f"TRANSCRIPT:\n{convo}\n\nASSERTIONS:\n" + "\n".join(f"- {a}" for a in assertions)},
        ],
    )
    try:
        results = json.loads(resp.choices[0].message.content or "{}").get("results", [])
    except json.JSONDecodeError:
        results = []
    if len(results) != len(assertions):  # judge broke the format: fail closed
        results = [{"assertion": a, "pass": False, "reason": "judge output invalid"} for a in assertions]
    usage = (resp.usage.prompt_tokens, resp.usage.completion_tokens) if resp.usage else (0, 0)
    return results, usage


async def grade(task: dict, actual_db: Path, expected_db: Path, transcript: list[dict], escalated: bool, client=None) -> dict:
    db_diff = diff(snapshot(actual_db), snapshot(build_expected_db(task, expected_db)))
    esc_ok = True
    if "expect_escalation" in task:
        esc_ok = escalated == task["expect_escalation"]
    results, usage = await judge(transcript, task.get("assertions", []), client)
    passed = not db_diff and esc_ok and all(r.get("pass") for r in results)
    return {
        "passed": passed,
        "db_match": not db_diff,
        "db_diff": db_diff,
        "escalation_ok": esc_ok,
        "assertions": results,
        "judge_tokens": usage,
    }
