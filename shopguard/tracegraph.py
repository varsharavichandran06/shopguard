"""Graphviz (DOT) builders for the Harness and Observability tabs. Pure functions that return DOT text.

Colors: green = ok, amber = warning or refused by a rule, red = failed, blue = info or in use, grey = not used.
"""
import json

from .flow import MCP_TOOLS, is_error, tool_kind

COLORS = {  # status: (fill, border)
    "ok": ("#0f3d2a", "#22c55e"),
    "warn": ("#4a3410", "#f59e0b"),
    "fail": ("#4c1717", "#ef4444"),
    "info": ("#10294d", "#3b82f6"),
    "idle": ("#151c2c", "#475569"),
}
HEADER = (
    'bgcolor="transparent"; fontname="Helvetica"; '
    'node [shape=box style="rounded,filled" fontname="Helvetica" fontsize=10 fontcolor="#e5e7eb" margin="0.14,0.08"]; '
    'edge [color="#64748b" fontcolor="#9ca3af" fontname="Helvetica" fontsize=9 arrowsize=0.7];'
)


FLOW_HEADER = HEADER.replace("fontsize=10", "fontsize=9").replace('margin="0.14,0.08"', 'margin="0.1,0.05"')


def esc(text, limit: int = 70) -> str:
    s = str(text if text is not None else "").replace("\r", "")
    s = " ".join(s.split())
    if len(s) > limit:
        s = s[: limit - 1] + "..."
    return s.replace("\\", "\\\\").replace('"', '\\"')


def _node(nid: str, label_lines: list[str], status: str = "idle", shape: str = "box", turn_color: str | None = None) -> str:
    fill, border = COLORS[status]
    if turn_color and status == "info":
        border = turn_color  # neutral nodes carry the turn's color; ok / warn / fail keep their meaning
    label = "\\n".join(label_lines)
    return f'{nid} [label="{label}" fillcolor="{fill}" color="{border}" shape={shape}];'


def _short_args(args, limit: int = 60) -> str:
    try:
        return esc(json.dumps(args, separators=(",", ":"), default=str), limit)
    except Exception:
        return esc(args, limit)


def _call_status(call: dict) -> str:
    out = call.get("output")
    if call.get("tool") == "handoff":
        return "info"
    if is_error(out):
        return "fail" if "Internal error" in str(out) else "warn"
    return "ok"


TURN_COLORS = ["#38bdf8", "#a78bfa", "#f472b6", "#fb923c", "#2dd4bf", "#facc15", "#a3e635", "#f87171"]


def turn_color(n: int) -> str:
    return TURN_COLORS[(n - 1) % len(TURN_COLORS)]


def turn_cluster(t: dict, n: int, checks: list[dict] | None = None, model: str = "gpt-5-mini") -> tuple[str, str, str]:
    """DOT for one turn, drawn in that turn's own color. Returns (dot, first_node_id, last_node_id)."""
    p, tc = f"t{n}", turn_color(n)
    lines = [f'subgraph cluster_{p} {{ label="Turn {n}"; labeljust=l; fontcolor="{tc}"; fontsize=11; color="{tc}"; '
             f'style="rounded,filled"; fillcolor="{tc}12"; penwidth=1.6;']
    lines.append(_node(f"{p}_msg", ["Customer", f'\\"{esc(t.get("user", ""), 34)}\\"'], "info", turn_color=tc))
    glabel = ["Guardrail: " + (f"BLOCKED ({t['guardrail']})" if t.get("guardrail") else "passed")]
    lines.append(_node(f"{p}_guard", glabel, "warn" if t.get("guardrail") else "ok", turn_color=tc))
    edges = [f'{p}_msg -> {p}_guard [color="{tc}"];']

    if t.get("guardrail"):
        lines.append(_node(f"{p}_reply", ["Safe reply", "(agent not called)"], "warn", turn_color=tc))
        edges.append(f'{p}_guard -> {p}_reply [color="{tc}" label="blocked"];')
        lines.append("}")
        return "\n".join(lines + edges), f"{p}_msg", f"{p}_reply"

    lines.append(_node(f"{p}_agent", [f"Support agent ({model})"], "info", turn_color=tc))
    edges.append(f'{p}_guard -> {p}_agent [color="{tc}"];')
    last = f"{p}_agent"
    mcp, func = [], []
    for i, c in enumerate(t.get("tool_calls") or [], 1):
        nid, tool = f"{p}_c{i}", c.get("tool")
        kind = tool_kind(tool)
        if kind == "handoff":
            lines.append(_node(f"{p}_esc", ["Escalation agent", "human takes over"], "info", turn_color=tc))
            edges.append(f'{last} -> {p}_esc [color="{tc}" label="{i}. handoff"];')
            last = f"{p}_esc"
            continue
        out = c.get("output")
        label = [f"{i}. {tool}", f"in:  {_short_args(c.get('args'), 38)}", f"out: {esc(out, 38) if out else '(none)'}"]
        node = _node(nid, label, _call_status(c), turn_color=tc)
        (mcp if kind == "mcp" else func).append(node)
        edges.append(f'{last} -> {nid} [color="{tc}"];')
        last = nid
    if mcp:
        lines.append(f'subgraph cluster_{p}_mcp {{ label="MCP server"; labeljust=l; fontsize=9; fontcolor="#7dd3fc"; color="#1e3a5f"; style="dashed"; ' + " ".join(mcp) + " }")
    lines += func
    rstatus = "ok"
    if checks:
        levels = {c["level"] for c in checks}
        rstatus = "fail" if "fail" in levels else "warn" if "warn" in levels else "ok"
    lines.append(_node(f"{p}_reply", ["Reply", f'\\"{esc(t.get("reply", ""), 40)}\\"'], rstatus, turn_color=tc))
    edges.append(f'{last} -> {p}_reply [color="{tc}"];')
    lines.append("}")
    return "\n".join(lines + edges), f"{p}_msg", f"{p}_reply"


def conversation_graph(turns: list[dict], checks_by_turn: dict[int, list[dict]] | None = None, model: str = "gpt-5-mini", start: int = 1) -> str:
    """The actual flow: every turn, every agent step and tool call with its input and output.
    Each turn has its own color. `start` is the number of the first turn (so one turn keeps its color)."""
    parts = [f"digraph G {{ rankdir=TB; ranksep=0.22; nodesep=0.18; {FLOW_HEADER}"]
    prev_last = None
    for i, t in enumerate(turns):
        n = start + i
        dot, first, last = turn_cluster(t, n, (checks_by_turn or {}).get(n), model)
        parts.append(dot)
        if prev_last:
            parts.append(f'{prev_last} -> {first} [style=dashed color="{turn_color(n)}"];')
        prev_last = last
    parts.append("}")
    return "\n".join(parts)


def expected_graph(steps: list[dict], title: str = "Expected flow") -> str:
    """The expected flow for a case, each step colored by whether the run matched it."""
    status_map = {"ok": "ok", "refused": "warn", "missing": "fail", "wrong_args": "fail", "out_of_order": "warn"}
    parts = [f"digraph G {{ rankdir=TB; {HEADER}"]
    parts.append(_node("start", [title], "info", "ellipse"))
    prev = "start"
    for i, s in enumerate(steps, 1):
        nid = f"s{i}"
        args = f"args: {_short_args(s['args'], 56)}" if s.get("args") else "any arguments"
        verdict = {"ok": "matched", "missing": "NOT CALLED", "wrong_args": "WRONG ARGUMENTS", "out_of_order": "WRONG ORDER", "refused": "REFUSED BY TOOL"}[s["status"]]
        parts.append(_node(nid, [f"{i}. {s['label']}", args, verdict], status_map[s["status"]]))
        parts.append(f"{prev} -> {nid};")
        prev = nid
    if not steps:
        parts.append(_node("none", ["No required tool calls", "(see the rules below)"], "idle"))
        parts.append("start -> none;")
    parts.append("}")
    return "\n".join(parts)


def architecture_graph(counts: dict, flagged_tools: set[str] | None = None, model: str = "gpt-5-mini") -> str:
    """The whole system, with live counts. Nodes light up when they were used in this session."""
    tools, errors = counts.get("tools", {}), counts.get("errors", {})
    flagged_tools = flagged_tools or set()
    t = counts.get("turns", 0)

    def used(n):
        return tools.get(n, 0)

    def tool_node(name):
        n, e = used(name), errors.get(name, 0)
        status = "idle" if n == 0 else "fail" if name in flagged_tools else "warn" if e else "ok"
        lines = [name, f"{n} call(s)" + (f", {e} refused" if e else "")]
        return _node(f"tool_{name}", lines, status)

    parts = [f"digraph G {{ rankdir=LR; {HEADER}"]
    parts.append(_node("cust", ["Customer", f"{t} message(s)"], "info" if t else "idle", "ellipse"))
    gstatus = "idle" if not t else "warn" if counts.get("blocked") else "ok"
    parts.append(_node("guard", ["Input guardrail", "card regex + Luhn", "injection check (gpt-4.1-nano)",
                                 f"passed {counts.get('agent_turns', 0)} / blocked {counts.get('blocked', 0)}"], gstatus))
    sstatus = "idle" if not counts.get("agent_turns") else "fail" if "agent" in flagged_tools else "info"
    parts.append(_node("support", ["Support agent", model, f"{counts.get('agent_turns', 0)} turn(s)"], sstatus))
    parts.append(_node("search", ["search_policy", "function tool", f"{used('search_policy')} call(s)"],
                       "idle" if not used("search_policy") else "ok"))
    parts.append(_node("retr", ["Hybrid retrieval", "BM25 + embeddings (RRF)", "relevance floor"], "idle" if not used("search_policy") else "ok"))
    parts.append(_node("docs", ["Policy documents", "returns, exchanges, shipping, faq, escalation"], "idle" if not used("search_policy") else "ok"))
    parts.append('subgraph cluster_mcp { label="MCP server: shopguard-orders (stdio)"; fontcolor="#7dd3fc"; color="#1e3a5f"; style="dashed"; '
                 + " ".join(tool_node(n) for n in MCP_TOOLS) + " }")
    any_tool = any(used(n) for n in MCP_TOOLS)
    parts.append(_node("rules", ["Business rules (rules.py)", "30 day window, final sale,", "stock, ownership, status"], "ok" if any_tool else "idle"))
    parts.append(_node("db", ["SQLite store", "orders, items, stock"], "ok" if any_tool else "idle", "cylinder"))
    parts.append(_node("sess", ["Session file", "who is verified"], "ok" if used("verify_user") else "idle"))
    hand = counts.get("handoffs", 0)
    parts.append(_node("esc", ["Escalation agent", f"{hand} handoff(s)"], "info" if hand else "idle"))
    parts.append(_node("human", ["Human teammate"], "info" if hand else "idle", "ellipse"))

    def edge(a, b, n=None, label=""):
        on = bool(n)
        style = 'color="#38bdf8" penwidth=2' if on else 'color="#334155"'
        lab = f' label="{label}"' if label else ""
        return f"{a} -> {b} [{style}{lab}];"

    parts += [edge("cust", "guard", t), edge("guard", "support", counts.get("agent_turns")),
              edge("guard", "cust", counts.get("blocked"), "blocked reply"),
              edge("support", "search", used("search_policy")), edge("search", "retr", used("search_policy")), edge("retr", "docs", used("search_policy"))]
    for n in MCP_TOOLS:
        parts.append(edge("support", f"tool_{n}", used(n)))
        parts.append(edge(f"tool_{n}", "rules", used(n)))
    parts += [edge("rules", "db", any_tool), edge("tool_verify_user", "sess", used("verify_user")),
              edge("support", "esc", hand), edge("esc", "human", hand), edge("support", "cust", counts.get("agent_turns"), "reply")]
    parts.append("}")
    return "\n".join(parts)


def eval_loop_graph() -> str:
    """The offline side of the harness: how a run is produced and graded."""
    parts = [f"digraph G {{ rankdir=LR; {HEADER}"]
    steps = [
        ("case", "Scripted case|customer messages + rules"), ("agent", "Agent + MCP tools|real run"),
        ("trace", "Trace|every call, input, output"), ("rules", "Rule checks|required, forbidden, escalation"),
        ("db", "Store diff|expected vs actual database"), ("gate", "CI gate|all cases pass -> build"),
        ("ui", "Observability tab|shows the build result"),
    ]
    for nid, text in steps:
        title, sub = text.split("|")
        parts.append(_node(nid, [title, sub], "info" if nid in ("gate", "ui") else "idle"))
    chain = [s[0] for s in steps]
    parts += [f"{a} -> {b};" for a, b in zip(chain, chain[1:])]
    parts.append("}")
    return "\n".join(parts)
