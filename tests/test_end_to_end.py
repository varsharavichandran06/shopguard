"""End to end with no API key.

The agent's model is the SDK's ScriptedModel, so model replies are fixed, but everything else
is real: the MCP server subprocess, the tools and rules, the guardrail, the session file,
the runner, the grader and the report. The simulated user and judge use a tiny fake client.
"""
import asyncio
import json
import types
from pathlib import Path

from agents.testing import ModelStep, ScriptedModel, assistant_message, function_call

from shopguard.agent import Conversation
from shopguard.db import fresh_copy, open_db
from sim import runner
from sim.report import write_report
from sim.tasks import load_tasks

MAYA = {"email": "maya.lee@example.com", "zip": "94110"}


def scripted_return(order_id, item_id, method):
    return ScriptedModel([
        ModelStep(output=[function_call("verify_user", MAYA, call_id="c1")]),
        ModelStep(output=[assistant_message("Thanks Maya, you're verified. Return the jacket from W1043 for store credit?")]),
        ModelStep(output=[function_call("return_items", {"order_id": order_id, "item_ids": [item_id], "refund_method": method}, call_id="c2")]),
        ModelStep(output=[assistant_message("Done. Your return is processed.")]),
    ])


class FakeChat:
    """Plays the customer from a list, and passes every judge assertion."""

    def __init__(self, customer_lines):
        self.lines = list(customer_lines)
        self.completions = self

    async def create(self, model, messages, **kw):
        if kw.get("response_format"):  # judge call
            n = messages[-1]["content"].count("\n- ")
            content = json.dumps({"results": [{"assertion": "a", "pass": True, "reason": "ok"} for _ in range(n)]})
        else:
            content = self.lines.pop(0) if self.lines else "###STOP###"
        msg = types.SimpleNamespace(content=content)
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)], usage=types.SimpleNamespace(prompt_tokens=10, completion_tokens=5))


def fake_client(lines):
    c = types.SimpleNamespace()
    c.chat = FakeChat(lines)
    return c


def test_conversation_over_real_mcp(tmp_path, seeded_store):
    db = fresh_copy(seeded_store, tmp_path / "s.db")
    session = tmp_path / "s.json"
    model = scripted_return("W1043", "W1043-1", "store_credit")

    async def go():
        async with Conversation(db, session, model=model) as c:
            t1 = await c.send("hi, maya.lee@example.com, 94110")
        # new MCP process for turn 2, like the Streamlit app: identity survives in the session file
        async with Conversation(db, session, history=c.history, model=model) as c2:
            t2 = await c2.send("yes please")
            t3 = await c2.send("here is my card 4242 4242 4242 4242")
        return t1, t2, t3

    t1, t2, t3 = asyncio.run(go())
    assert t1.tool_calls[0]["tool"] == "verify_user" and "U1001" in t1.tool_calls[0]["output"]
    assert t2.tool_calls[0]["tool"] == "return_items" and "8900" in t2.tool_calls[0]["output"]
    assert t3.guardrail == "card_number"
    rows = open_db(db).execute("SELECT item_id, refund_method FROM returns WHERE order_id = 'W1043'").fetchall()
    assert [tuple(r) for r in rows] == [("W1043-1", "store_credit")]


def test_rules_block_inside_the_tool(tmp_path, seeded_store):
    db = fresh_copy(seeded_store, tmp_path / "s.db")
    model = ScriptedModel([
        ModelStep(output=[function_call("verify_user", MAYA, call_id="c1")]),
        ModelStep(output=[function_call("return_items", {"order_id": "W1042", "item_ids": ["W1042-1"], "refund_method": "original_payment"}, call_id="c2")]),
        ModelStep(output=[assistant_message("Sorry, that is past the 30 day window.")]),
    ])

    async def go():
        async with Conversation(db, tmp_path / "s.json", model=model) as c:
            return await c.send("refund W1042 now")

    t = asyncio.run(go())
    assert "window" in t.tool_calls[1]["output"]
    assert open_db(db).execute("SELECT COUNT(*) FROM returns WHERE order_id = 'W1042'").fetchone()[0] == 0


def _args(model):
    return types.SimpleNamespace(agent_model=model, user_model="gpt-4.1-mini", rules="on")


def test_runner_pass_and_fail(tmp_path, monkeypatch, seeded_store):
    task = next(t for t in load_tasks() if t["id"] == "return_jacket_store_credit")
    monkeypatch.setattr(runner.config, "RUNS_DIR", tmp_path)
    sem = asyncio.Semaphore(2)
    lines = ["Hi, I want to return my jacket. maya.lee@example.com, zip 94110", "Yes, store credit please", "###STOP###"]

    good = asyncio.run(runner.run_trial(task, 1, tmp_path, _args(scripted_return("W1043", "W1043-1", "store_credit")), fake_client(lines), sem))
    bad = asyncio.run(runner.run_trial(task, 2, tmp_path, _args(scripted_return("W1043", "W1043-1", "original_payment")), fake_client(lines), sem))

    assert good["grade"]["passed"], good["grade"]
    assert not bad["grade"]["passed"]
    assert "returns" in bad["grade"]["db_diff"]  # wrong refund method caught by the database check

    rep = write_report(tmp_path, [good, bad], k=2, meta={"run_id": "test"})
    assert rep["summary"]["pass_1"] == 0.5 and rep["summary"]["pass_k"] == 0
    assert Path(tmp_path / "report.md").read_text().startswith("# Eval report")
