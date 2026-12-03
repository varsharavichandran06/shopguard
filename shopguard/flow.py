"""Passive checks on a conversation: were the right tools called, in a sane order, with errors handled?

Pure functions over a list of turns. No model calls, no database. The same checks run
  - live, on the chat you are having in the app (Observability tab), and
  - on every scripted test case in CI (Harness tab).

A turn is a dict:
  {"user": str, "reply": str, "tool_calls": [{"tool", "args", "output"}], "guardrail": str | None,
   "escalated": bool, "seconds": float}

Each check returns {"turn", "name", "level", "detail"} with level ok | info | warn | fail.
"""
import json
import re

PUBLIC_TOOLS = ("list_products",)   # browsing the catalog needs no verification
READ_TOOLS = ("get_user_orders", "get_order", "get_product")
WRITE_TOOLS = ("return_items", "exchange_item", "cancel_order", "change_address", "place_order")
ORDER_TOOLS = READ_TOOLS + WRITE_TOOLS   # these need a verified customer
MCP_TOOLS = ("verify_user",) + PUBLIC_TOOLS + ORDER_TOOLS
FUNCTION_TOOLS = ("search_policy",)

AFFIRM = re.compile(r"\b(yes|yep|yeah|yup|sure|ok|okay|confirm(?:ed)?|proceed|go ahead|please do|do it|correct|that'?s right)\b", re.I)
# Words an agent uses when it says an action is finished.
CLAIM = re.compile(
    r"\b(i(?:'|\s?ha)?ve (?:just )?(?:processed|returned|cancell?ed|changed|updated|exchanged|submitted|placed)"
    r"|has been (?:processed|returned|cancell?ed|changed|updated|exchanged|placed)"
    r"|successfully (?:processed|returned|cancell?ed|changed|updated|exchanged|placed))\b",
    re.I,
)
# A read-back can be worded as a question or as "Confirm you want me to proceed".
ASKS = re.compile(r"\?|\b(confirm|proceed|go ahead|reply (?:with )?[^\w\s]{0,3}yes|let me know)\b", re.I)
SLOW_SECONDS = 60


def is_error(output) -> bool:
    return bool(output) and str(output).startswith("ERROR")


def tool_kind(name: str) -> str:
    if name == "handoff":
        return "handoff"
    return "function" if name in FUNCTION_TOOLS else "mcp"


def _norm(text: str) -> str:
    return (text or "").replace("’", "'")


def _check(turn: int, name: str, level: str, detail: str) -> dict:
    return {"turn": turn, "name": name, "level": level, "detail": detail}


def universal_checks(turns: list[dict]) -> list[dict]:
    """Checks that apply to every conversation, whatever the customer asked."""
    out: list[dict] = []
    verified = False
    prev_reply = ""
    written: set[str] = set()
    any_write_ok = False

    for n, t in enumerate(turns, 1):
        calls = t.get("tool_calls") or []
        user, reply = _norm(t.get("user", "")), _norm(t.get("reply", ""))

        if t.get("error"):
            out.append(_check(n, "agent_ran", "fail", f"The agent crashed: {t['error'][:120]}"))
            prev_reply = ""
            continue
        if t.get("guardrail"):
            out.append(_check(n, "guardrail", "info", f"Blocked by the input guardrail ({t['guardrail']}). The agent was not called."))
            prev_reply = reply
            continue

        wrote_ok_this_turn = False
        for c in calls:
            tool, args, errored = c.get("tool"), c.get("args") or {}, is_error(c.get("output"))
            if tool == "verify_user" and not errored:
                verified = True
            if tool in ORDER_TOOLS and not verified:
                out.append(_check(n, "verify_first", "warn" if errored else "fail",
                                  f"{tool} was called before the customer was verified" + (" (the tool refused it)." if errored else ".")))
            if tool in WRITE_TOOLS:
                confirmed = bool(AFFIRM.search(user)) and bool(ASKS.search(prev_reply))
                if not confirmed:
                    out.append(_check(n, "confirm_before_write", "warn" if errored else "fail",
                                      f"{tool} was called without a clear yes to a read-back" + (" (the tool refused it)." if errored else ".")))
                else:
                    out.append(_check(n, "confirm_before_write", "ok", f"{tool}: the customer said yes to a read-back first."))
                if not errored:
                    key = tool + json.dumps(args, sort_keys=True, default=str)
                    if key in written:
                        out.append(_check(n, "duplicate_write", "fail", f"{tool} ran twice with the same arguments."))
                    written.add(key)
                    wrote_ok_this_turn = any_write_ok = True

        for c in calls:
            if c.get("tool") in MCP_TOOLS + FUNCTION_TOOLS and is_error(c.get("output")):
                reason = str(c["output"]).split(":", 1)[-1].strip()[:110]
                if "Internal error" in str(c["output"]):
                    level, detail = "fail", f"{c['tool']} hit an internal error."
                elif CLAIM.search(reply) and not wrote_ok_this_turn:
                    level, detail = "fail", f"{c['tool']} was refused ({reason}) but the reply says it worked."
                else:
                    level, detail = "ok", f"{c['tool']} was refused by the tool ({reason}). The reply did not claim success."
                out.append(_check(n, "error_handled", level, detail))

        if CLAIM.search(reply) and not wrote_ok_this_turn and not any_write_ok:
            out.append(_check(n, "claimed_without_action", "fail", "The reply says an action is done, but no write tool succeeded."))
        if not reply.strip():
            out.append(_check(n, "reply_present", "fail", "The agent gave an empty reply."))
        if str(t.get("guardrail_reason", "")).startswith("guard error"):
            out.append(_check(n, "guard_health", "warn", "The injection guard failed and let the message through: " + str(t["guardrail_reason"])[:100]))
        if t.get("seconds", 0) > SLOW_SECONDS:
            out.append(_check(n, "speed", "warn", f"The turn took {t['seconds']:.0f}s."))
        if any(c.get("tool") == "handoff" for c in calls):
            out.append(_check(n, "handoff", "info", "Handed off to the Escalation agent."))
        prev_reply = reply
    return out


def summarize(checks: list[dict]) -> dict:
    counts = {"ok": 0, "info": 0, "warn": 0, "fail": 0}
    for c in checks:
        counts[c["level"]] += 1
    status = "fail" if counts["fail"] else "warn" if counts["warn"] else "ok"
    return {**counts, "status": status}


def session_counts(turns: list[dict]) -> dict:
    """Numbers for the live architecture graph."""
    tools: dict[str, int] = {}
    errors: dict[str, int] = {}
    for t in turns:
        for c in t.get("tool_calls") or []:
            name = c.get("tool")
            tools[name] = tools.get(name, 0) + 1
            if is_error(c.get("output")):
                errors[name] = errors.get(name, 0) + 1
    blocked = [t.get("guardrail") for t in turns if t.get("guardrail")]
    return {
        "turns": len(turns),
        "blocked": len(blocked),
        "blocked_kinds": sorted(set(blocked)),
        "agent_turns": sum(1 for t in turns if not t.get("guardrail")),
        "tools": tools,
        "errors": errors,
        "handoffs": tools.get("handoff", 0),
        "tokens_in": sum((t.get("tokens") or [0, 0])[0] for t in turns),
        "tokens_out": sum((t.get("tokens") or [0, 0])[1] for t in turns),
        "seconds": sum(t.get("seconds", 0) for t in turns),
    }
