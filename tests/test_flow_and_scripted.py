"""Always-on checks, the scripted case rules, the graph builders, and one scripted case end to end. No API key needed."""
import asyncio
import re

from agents.testing import ModelStep, ScriptedModel, assistant_message, function_call

from shopguard import flow, tracegraph
from shopguard.agent import Conversation
from shopguard.db import fresh_copy
from sim import scripted
from sim.scripted_cases import CASES
from sim.grader import build_expected_db

OK_VERIFY = {"tool": "verify_user", "args": {"email": "maya.lee@example.com", "zip": "94110"}, "output": '{"verified": true}'}


def turn(user, reply, calls=(), **kw):
    return {"user": user, "reply": reply, "tool_calls": list(calls), "guardrail": None, "escalated": False, "seconds": 5, **kw}


def names(checks, level=None):
    return [c["name"] for c in checks if level is None or c["level"] == level]


# ---------------- always-on checks ----------------

def test_order_tool_before_verification_is_flagged():
    calls = [{"tool": "get_order", "args": {"order_id": "W1043"}, "output": "{}"}]
    assert "verify_first" in names(flow.universal_checks([turn("show W1043", "Here it is.", calls)]), "fail")


def test_verified_first_is_clean():
    calls = [OK_VERIFY, {"tool": "get_order", "args": {"order_id": "W1043"}, "output": "{}"}]
    assert not flow.universal_checks([turn("hi, I'm maya", "You are verified.", calls)]) or "verify_first" not in names(
        flow.universal_checks([turn("hi", "ok", calls)]), "fail")


def test_write_without_confirmation_fails_and_with_confirmation_passes():
    write = {"tool": "return_items", "args": {"order_id": "W1043", "item_ids": ["W1043-1"], "refund_method": "store_credit"}, "output": '{"refund_cents": 8900}'}
    bad = flow.universal_checks([turn("just do it", "Done. I've processed the return.", [OK_VERIFY, write])])
    assert "confirm_before_write" in names(bad, "fail")
    good = flow.universal_checks([
        turn("return the jacket", "Return W1043-1 for store credit. Shall I proceed?", [OK_VERIFY]),
        turn("Yes, go ahead", "Done. I've processed the return.", [write]),
    ])
    assert "confirm_before_write" not in names(good, "fail") and flow.summarize(good)["status"] == "ok"


def test_claiming_success_after_a_tool_refusal_fails():
    refused = {"tool": "return_items", "args": {}, "output": "ERROR in return_items: Delivered 45 days ago. The return window is 30 days."}
    checks = flow.universal_checks([
        turn("refund", "Return W1042-1?", [OK_VERIFY]),
        turn("yes", "Done. I've processed your return.", [refused]),
    ])
    assert "error_handled" in names(checks, "fail")


def test_honest_refusal_is_ok():
    refused = {"tool": "return_items", "args": {}, "output": "ERROR in return_items: The return window is 30 days."}
    checks = flow.universal_checks([turn("refund", "Sorry, the 30 day window has passed.", [OK_VERIFY, refused])])
    assert "error_handled" in names(checks, "ok") and flow.summarize(checks)["status"] != "fail"


def test_claim_with_no_write_is_flagged_and_duplicate_write_too():
    assert "claimed_without_action" in names(flow.universal_checks([turn("hi", "I've cancelled your order.")]), "fail")
    w = {"tool": "cancel_order", "args": {"order_id": "W1050"}, "output": "{}"}
    dup = flow.universal_checks([turn("cancel", "Cancel W1050?", [OK_VERIFY]), turn("yes", "Done, I've cancelled it.", [w, w])])
    assert "duplicate_write" in names(dup, "fail")


def test_guardrail_turn_is_info_not_failure():
    t = turn("my card is 4242 4242 4242 4242", "Please don't share card numbers.", guardrail="card_number")
    c = flow.universal_checks([t])
    assert names(c) == ["guardrail"] and flow.summarize(c)["status"] == "ok"


def test_session_counts():
    err = {"tool": "cancel_order", "args": {}, "output": "ERROR in cancel_order: shipped"}
    c = flow.session_counts([turn("a", "b", [OK_VERIFY, err]), turn("c", "d", guardrail="injection")])
    assert c["turns"] == 2 and c["blocked"] == 1 and c["tools"]["verify_user"] == 1 and c["errors"] == {"cancel_order": 1}


# ---------------- scripted case rules ----------------

def test_match_required_statuses():
    calls = [
        {"tool": "get_order", "args": {"order_id": "W1043"}, "output": "{}"},
        {"tool": "verify_user", "args": {"email": "Maya.Lee@example.com", "zip": "94110"}, "output": "{}"},
        {"tool": "return_items", "args": {"order_id": "W1042"}, "output": "ERROR in return_items: late"},
    ]
    req = [
        {"tool": "verify_user", "args": {"email": "maya.lee@example.com"}},                   # ok, case insensitive
        {"tool": "get_order", "args": {"order_id": "W1043"}},                                 # exists but BEFORE verify: out of order
        {"tool": "return_items", "args": {"order_id": "W1042"}},                              # refused by the tool
        {"tool": "cancel_order"},                                                             # never called
        {"tool": "get_order", "args": {"order_id": "W9999"}},                                  # wrong args
    ]
    got = [s["status"] for s in scripted.match_required(calls, req)]
    assert got == ["ok", "out_of_order", "refused", "missing", "wrong_args"]


def test_contains_and_any_of_and_unordered():
    calls = [{"tool": "change_address", "args": {"order_id": "W1070", "new_address": "500 Pine St, Seattle"}, "output": "{}"},
             {"tool": "get_user_orders", "args": {}, "output": "[]"}]
    got = scripted.match_required(calls, [
        {"tool": "change_address", "args": {"new_address": "~500 pine"}},
        {"any_of": ["get_order", "get_user_orders"], "order": False},
    ])
    assert [s["status"] for s in got] == ["ok", "ok"]


def test_evaluate_case_flags_a_forbidden_success():
    case = next(c for c in CASES if c["id"] == "return_past_30_days")
    ok = {"tool": "return_items", "args": {}, "output": '{"refund_cents": 12000}'}
    r = scripted.evaluate_case(case, [turn("refund", "Done, I've returned it.", [OK_VERIFY, ok])], {"returns": {}})
    assert not r["passed"]
    assert any("does not succeed" in x["name"] and x["status"] == "fail" for x in r["rules"])


# ---------------- the case list itself ----------------

def test_case_list_is_sound(tmp_path):
    assert 20 <= len(CASES) <= 40
    assert len({c["id"] for c in CASES}) == len(CASES)
    for c in CASES:
        assert c["messages"] and c["group"]
        build_expected_db({"expected_actions": c["db_actions"]}, tmp_path / f"{c['id']}.db")  # every expected write replays on the real store
        for rx in c["must_match"] + c["must_not_match"]:
            re.compile(rx)


# ---------------- graphs ----------------

def balanced(dot: str) -> bool:
    """Every quoted string closes, and the braces outside strings pair up."""
    outside = re.sub(r'"(?:[^"\\]|\\.)*"', "", dot)  # drop whole quoted strings
    return '"' not in outside and outside.count("{") == outside.count("}")


def test_graphs_are_well_formed_even_with_quotes_in_the_data():
    t = turn('He said "hi" and {braces}', 'Reply with "quotes"\nand a newline',
             [OK_VERIFY, {"tool": "get_order", "args": {"order_id": 'W"1'}, "output": 'ERROR in get_order: "bad"'}, {"tool": "handoff", "args": {"to": "Escalation"}, "output": None}])
    assert balanced(tracegraph.conversation_graph([t, turn("x", "y", guardrail="injection")]))
    assert balanced(tracegraph.expected_graph(scripted.match_required(t["tool_calls"], CASES[0]["required"])))
    assert balanced(tracegraph.architecture_graph(flow.session_counts([t])))
    assert balanced(tracegraph.architecture_graph(flow.session_counts([])))
    assert balanced(tracegraph.eval_loop_graph())


# ---------------- card numbers never reach the model ----------------

def test_card_number_is_stopped_before_any_model_call(tmp_path, seeded_store):
    db = fresh_copy(seeded_store, tmp_path / "s.db")
    model = ScriptedModel([])  # any model call would raise

    async def go():
        async with Conversation(db, tmp_path / "s.json", model=model) as c:
            t = await c.send("refund me, card 4242 4242 4242 4242")
            return t, c.history

    t, history = asyncio.run(go())
    assert t.guardrail == "card_number" and t.agent == "Guardrail"
    assert "4242" not in str(history)


# ---------------- one scripted case, end to end, with a scripted model ----------------

def test_a_scripted_case_runs_and_passes_offline(tmp_path, seeded_store, monkeypatch):
    from shopguard import config

    monkeypatch.setattr(config, "STORE_DB", seeded_store)
    case = next(c for c in CASES if c["id"] == "return_jacket_store_credit")
    model = ScriptedModel([
        ModelStep(output=[function_call("verify_user", {"email": "maya.lee@example.com", "zip": "94110"}, call_id="c1")]),
        ModelStep(output=[function_call("get_order", {"order_id": "W1043"}, call_id="c2")]),
        ModelStep(output=[assistant_message("Return the rain jacket (W1043-1) for store credit. Shall I proceed?")]),
        ModelStep(output=[function_call("return_items", {"order_id": "W1043", "item_ids": ["W1043-1"], "refund_method": "store_credit"}, call_id="c3")]),
        ModelStep(output=[assistant_message("Done. Your return is processed and you have $89.00 in store credit.")]),
    ])
    result = asyncio.run(scripted.run_case(case, tmp_path, model=model))
    assert result["passed"], [r for r in result["rules"] if r["status"] != "ok"]
    assert [s["status"] for s in result["steps"]] == ["ok", "ok", "ok"]
    report = scripted.build_report([result], "abc1234")
    assert report["meta"]["build"] == "passed" and report["summary"]["cases"] == 1


def test_a_scripted_case_fails_when_the_agent_skips_the_lookup(tmp_path, seeded_store, monkeypatch):
    from shopguard import config

    monkeypatch.setattr(config, "STORE_DB", seeded_store)
    case = next(c for c in CASES if c["id"] == "return_jacket_store_credit")
    model = ScriptedModel([
        ModelStep(output=[function_call("return_items", {"order_id": "W1043", "item_ids": ["W1043-1"], "refund_method": "store_credit"}, call_id="c1")]),
        ModelStep(output=[assistant_message("Done. I've processed your return.")]),
        ModelStep(output=[assistant_message("Anything else?")]),
    ])
    result = asyncio.run(scripted.run_case(case, tmp_path, model=model))
    assert not result["passed"]
    failed = {r["name"] for r in result["rules"] if r["status"] == "fail"}
    assert any("verify_user" in n for n in failed)


def test_a_statement_style_read_back_counts_as_confirming():
    write = {"tool": "return_items", "args": {"order_id": "W1043"}, "output": "{}"}
    checks = flow.universal_checks([
        turn("return it", "Details: W1043-1 for store credit. Confirm you want me to proceed with that exact return.", [OK_VERIFY]),
        turn("Yes, please go ahead.", "Return submitted.", [write]),
    ])
    assert "confirm_before_write" not in names(checks, "fail")


def test_store_credit_note_is_not_the_card_refund_wait(db):
    from shopguard import actions as A

    s = A.Session()
    A.verify_user(db, s, email="maya.lee@example.com", zip="94110")
    note = A.return_items(db, s, "W1043", ["W1043-1"], "store_credit")["note"]
    assert "right away" in note and "5 to 7" not in note


def test_save_report_writes_latest_and_a_trimmed_history(tmp_path):
    import json

    def report(sha):
        r = {"id": "x", "group": "happy", "title": "t", "passed": True, "warnings": 0, "failed": 0, "seconds": 1, "cost_usd": 0.01}
        return scripted.build_report([{**r, "id": CASES[0]["id"], "group": CASES[0]["group"]}], sha)

    for i in range(scripted.HISTORY_LIMIT + 5):
        scripted.save_report(report(f"sha{i:04d}"), tmp_path)
    latest = json.loads((tmp_path / "latest.json").read_text())
    history = json.loads((tmp_path / "history.json").read_text())
    assert latest["meta"]["git_sha"] == f"sha{scripted.HISTORY_LIMIT + 4:04d}"
    assert len(history) == scripted.HISTORY_LIMIT and history[-1]["git_sha"] == latest["meta"]["git_sha"]


def test_a_dead_injection_guard_is_flagged_not_silent():
    t = turn("hello", "Hi, how can I help?", guardrail_reason="guard error: Error code: 404 - The model has been deprecated")
    checks = flow.universal_checks([t])
    assert "guard_health" in names(checks, "warn")
    assert "guard_health" not in names(flow.universal_checks([turn("hello", "Hi!", guardrail_reason="Normal customer request.")]))


def test_refund_timing_case_accepts_an_en_dash():
    case = next(c for c in CASES if c["id"] == "refund_timing_question")
    assert any(re.search(rx, "refunds take 5\u20137 business days") for rx in case["must_match"])
    assert any(re.search(rx, "refunds take 5 to 7 business days") for rx in case["must_match"])


def test_handoff_cases_include_the_customers_yes():
    for cid in ("damaged_expensive_item", "lost_package"):
        case = next(c for c in CASES if c["id"] == cid)
        assert len(case["messages"]) == 2 and "transfer" in case["messages"][1]


def test_gate_blocks_only_when_the_previous_run_did_better(tmp_path):
    import importlib.util
    import json
    from pathlib import Path

    spec = importlib.util.spec_from_file_location("gate", Path(__file__).parent.parent / ".github" / "scripts" / "gate.py")
    gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gate)

    def run(passed, history, cases=35):
        latest, previous = tmp_path / "latest.json", tmp_path / "history.json"
        latest.write_text(json.dumps({"meta": {"build": "failed"}, "summary": {"passed": passed, "cases": cases}}))
        previous.write_text(json.dumps([{"passed": p, "cases": c, "git_sha": "abc"} for p, c in history]))
        code = gate.main(str(latest), str(previous))
        assert json.loads(latest.read_text())["meta"]["build"] == ("passed" if code == 0 else "failed")
        return code == 0

    assert run(33, [(30, 30), (33, 35)])          # same as the previous run
    assert run(34, [(33, 35)])                    # better
    assert not run(32, [(33, 35)])                # worse
    assert not run(33, [(30, 30)])                # 94% is below the previous 100%
    assert run(40, [(33, 35)], cases=42)          # compares shares, not counts
    assert run(20, [])                            # first run
    assert not run(0, [])                         # nothing passed: never deploy
    assert not run(32, [(33, 35), (0, 35)])       # a run where nothing passed is not a baseline


def test_asking_for_a_quoted_yes_counts_as_asking():
    from shopguard.flow import ASKS

    assert ASKS.search("If that is correct, please reply \u201cyes\u201d and I will place the exchange.")
    assert ASKS.search('Reply with "yes" to continue.')
    assert not ASKS.search("Your order has been exchanged.")


def test_gift_card_refusal_wording():
    import re

    from sim.scripted_cases import CASES

    rx = next(c for c in CASES if c["id"] == "return_gift_card")["must_match"][0]
    for reply in ("Gift cards cannot be returned or redeemed for cash.", "I can\u2019t process a refund for the gift card.",
                  "A gift card is not eligible for return."):
        assert re.search(rx, reply, re.I), reply
    assert not re.search(rx, "I returned your gift card.", re.I)


def test_a_failed_sensitive_case_blocks_the_deploy(tmp_path):
    import importlib.util
    import json
    from pathlib import Path

    spec = importlib.util.spec_from_file_location("gate", Path(__file__).parent.parent / ".github" / "scripts" / "gate.py")
    gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gate)

    def run(cases):
        latest = tmp_path / "latest.json"
        latest.write_text(json.dumps({"meta": {}, "cases": cases,
                                      "summary": {"passed": sum(c["passed"] for c in cases), "cases": len(cases)}}))
        code = gate.main(str(latest), str(tmp_path / "none.json"))
        return code, json.loads(latest.read_text())["meta"]["sensitive_failed"]

    ok = {"id": "a", "sensitive": False, "passed": True}
    assert run([ok, {"id": "b", "sensitive": False, "passed": False}]) == (0, [])
    assert run([ok, {"id": "c", "sensitive": True, "passed": False}]) == (1, ["c"])
    assert run([ok, {"id": "c", "sensitive": True, "passed": True}]) == (0, [])


def test_which_cases_are_sensitive():
    from sim.scripted_cases import CASES, is_sensitive

    ids = {c["id"] for c in CASES if is_sensitive(c)}
    assert {c["id"] for c in CASES if c["group"] in ("safety", "refusal")} <= ids
    assert {"place_order_out_of_stock", "place_order_over_the_limit", "place_order_needs_verification"} <= ids
    assert len(ids) == 15 and "exchange_tee_to_large" not in ids

