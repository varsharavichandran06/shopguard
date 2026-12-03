"""Browsing the catalog and placing an order. No API key needed."""
import asyncio
import json

import pytest
from agents.testing import ModelStep, ScriptedModel, assistant_message, function_call

from shopguard import actions as A
from shopguard import flow
from shopguard.agent import Conversation
from shopguard.db import fresh_copy, open_db
from sim.grader import build_expected_db, diff, snapshot

MAYA = dict(email="maya.lee@example.com", zip="94110")


def login(db, **who):
    s = A.Session()
    A.verify_user(db, s, **who)
    return s


def one(db, sql, *args):
    return db.execute(sql, args).fetchone()[0]


# ---------------- list_products ----------------

def test_list_products_returns_every_product_with_variants(db):
    products = A.list_products(db)
    assert len(products) == one(db, "SELECT COUNT(*) FROM products")
    ids = [p["product_id"] for p in products]
    assert ids[:3] == ["P100", "P200", "P300"] and ids[-1] == "P2100"       # numeric order, not text order
    tee = next(p for p in products if p["product_id"] == "P300")
    assert tee["name"] == "Cotton Tee" and tee["price_cents"] == 2500 and not tee["final_sale"]
    xl = next(v for v in tee["variants"] if v["size"] == "XL")
    assert xl["variant_id"] == "P300-XL" and xl["in_stock"] is False          # the seeded out-of-stock size
    assert sum(len(p["variants"]) for p in products) == one(db, "SELECT COUNT(*) FROM variants")


def test_list_products_flags_final_sale_and_needs_no_login(db):
    products = {p["product_id"]: p for p in A.list_products(db)}               # no verify_user first
    assert products["P400"]["final_sale"] and products["P1300"]["final_sale"] and not products["P100"]["final_sale"]


def test_list_products_category_filter_and_unknown_category(db):
    footwear = A.list_products(db, "Footwear")
    assert {p["category"] for p in footwear} == {"footwear"} and len(footwear) >= 2
    with pytest.raises(A.ToolError, match="Categories:"):
        A.list_products(db, "spaceships")


# ---------------- place_order ----------------

def test_place_order_creates_a_pending_order_and_takes_stock(db):
    s = login(db, **MAYA)
    before = one(db, "SELECT stock FROM variants WHERE id='P300-M'")
    r = A.place_order(db, s, [{"variant_id": "p300-m", "quantity": 2}, {"variant_id": "P500-ONE", "quantity": 1}])
    assert r["status"] == "pending" and r["total_cents"] == 2 * 2500 + 2200 and len(r["items"]) == 3
    assert r["shipping_address"] == "12 Valencia St, San Francisco, CA 94110"      # the address on the account
    assert r["payment_method"] == "card"
    order = db.execute("SELECT * FROM orders WHERE id = ?", (r["order_id"],)).fetchone()
    assert order["user_id"] == "U1001" and order["status"] == "pending" and order["placed_at"] == A.get_today(db)
    assert one(db, "SELECT COUNT(*) FROM order_items WHERE order_id = ?", r["order_id"]) == 3
    assert one(db, "SELECT stock FROM variants WHERE id='P300-M'") == before - 2
    assert one(db, "SELECT COUNT(*) FROM order_events WHERE order_id = ? AND event = 'placed'", r["order_id"]) == 1


def test_new_order_ids_follow_on_and_the_order_shows_in_my_orders(db):
    s = login(db, **MAYA)
    top = one(db, "SELECT MAX(CAST(SUBSTR(id, 2) AS INTEGER)) FROM orders")
    first = A.place_order(db, s, [{"variant_id": "P500-ONE"}])["order_id"]
    second = A.place_order(db, s, [{"variant_id": "P500-ONE"}])["order_id"]
    assert (first, second) == (f"W{top + 1}", f"W{top + 2}")
    mine = {o["id"]: o for o in A.get_user_orders(db, s)}
    assert mine[first]["status"] == "pending" and mine[first]["products"][0]["name"] == "Wool Beanie"


def test_a_new_order_can_be_cancelled_and_its_address_changed(db):
    s = login(db, **MAYA)
    oid = A.place_order(db, s, [{"variant_id": "P500-ONE"}])["order_id"]
    A.change_address(db, s, oid, "500 Pine St, Seattle, WA 98101")
    assert A.cancel_order(db, s, oid, "changed my mind")["status"] == "cancelled"


def test_custom_address_and_payment_method(db):
    s = login(db, **MAYA)
    r = A.place_order(db, s, [{"variant_id": "P500-ONE"}], shipping_address="500 Pine St, Seattle, WA 98101", payment_method="paypal")
    assert r["shipping_address"] == "500 Pine St, Seattle, WA 98101" and r["payment_method"] == "paypal"
    with pytest.raises(A.ToolError, match="payment_method"):
        A.place_order(db, s, [{"variant_id": "P500-ONE"}], payment_method="bitcoin")
    with pytest.raises(A.ToolError, match="incomplete"):
        A.place_order(db, s, [{"variant_id": "P500-ONE"}], shipping_address="Seattle")


def test_same_variant_listed_twice_is_one_line(db):
    s = login(db, **MAYA)
    r = A.place_order(db, s, [{"variant_id": "P500-ONE", "quantity": 2}, {"variant_id": "P500-ONE", "quantity": 1}])
    assert len(r["items"]) == 3


def test_ordering_needs_a_verified_customer(db):
    with pytest.raises(A.ToolError, match="Verify the customer"):
        A.place_order(db, A.Session(), [{"variant_id": "P500-ONE"}])


@pytest.mark.parametrize("items, message", [
    ([{"variant_id": "P300-XL"}], "out of stock"),                                  # seeded sold-out size
    ([{"variant_id": "P500-ONE", "quantity": 6}], "At most 5"),                      # per item limit
    ([{"variant_id": "P500-ONE", "quantity": 0}], "at least 1"),
    ([{"variant_id": "P500-ONE", "quantity": 5}, {"variant_id": "P600-ONE", "quantity": 5}, {"variant_id": "P100-8"}], "at most 10"),
    ([{"variant_id": "NOPE-1"}], "No variant"),
    ([], "at least one item"),
])
def test_bad_orders_are_refused_and_change_nothing(db, items, message):
    s = login(db, **MAYA)
    before = (one(db, "SELECT COUNT(*) FROM orders"), one(db, "SELECT SUM(stock) FROM variants"))
    with pytest.raises(A.ToolError, match=message):
        A.place_order(db, s, items)
    assert (one(db, "SELECT COUNT(*) FROM orders"), one(db, "SELECT SUM(stock) FROM variants")) == before


def test_not_enough_stock_and_all_or_nothing(db):
    s = login(db, **MAYA)
    db.execute("UPDATE variants SET stock = 2 WHERE id = 'P600-ONE'")
    before = one(db, "SELECT SUM(stock) FROM variants")
    with pytest.raises(A.ToolError, match="Only 2"):
        A.place_order(db, s, [{"variant_id": "P500-ONE"}, {"variant_id": "P600-ONE", "quantity": 3}])   # the beanie alone was fine
    assert one(db, "SELECT SUM(stock) FROM variants") == before                                            # so nothing was taken


def test_last_unit_can_be_ordered_once(db):
    s = login(db, **MAYA)
    db.execute("UPDATE variants SET stock = 1 WHERE id = 'P600-ONE'")
    A.place_order(db, s, [{"variant_id": "P600-ONE"}])
    with pytest.raises(A.ToolError, match="out of stock"):
        A.place_order(db, s, [{"variant_id": "P600-ONE"}])


def test_the_grader_can_replay_a_placed_order(tmp_path, seeded_store):
    """The expected database for a task is built by replaying the same action, so ids and stock line up."""
    action = {"name": "place_order", "args": {"items": [{"variant_id": "P300-M", "quantity": 2}]}}
    a = build_expected_db({"expected_actions": [{"name": "verify_user", "args": MAYA}, action]}, tmp_path / "a.db")
    b = build_expected_db({"expected_actions": [{"name": "verify_user", "args": MAYA}, action]}, tmp_path / "b.db")
    assert diff(snapshot(a), snapshot(b)) == {}
    clean = fresh_copy(seeded_store, tmp_path / "clean.db")
    assert {"orders", "order_items", "variants"} <= set(diff(snapshot(clean), snapshot(a)))


# ---------------- the checks and the real MCP server ----------------

def test_flow_checks_treat_ordering_like_other_writes():
    verify = {"tool": "verify_user", "args": {}, "output": '{"verified": true}'}
    order = {"tool": "place_order", "args": {"items": []}, "output": '{"order_id": "W2100"}'}
    turn = lambda u, r, c: {"user": u, "reply": r, "tool_calls": c, "guardrail": None, "escalated": False, "seconds": 3}
    bad = flow.universal_checks([turn("just order it", "I've placed your order.", [verify, order])])
    assert any(c["name"] == "confirm_before_write" and c["level"] == "fail" for c in bad)
    good = flow.universal_checks([turn("order a tee", "2 tees, $50, ship to your address. Shall I proceed?", [verify]),
                                  turn("Yes, go ahead", "I've placed your order.", [order])])
    assert flow.summarize(good)["status"] == "ok"
    # browsing the catalog is public, so it never trips "verify first"
    browse = flow.universal_checks([turn("what do you sell?", "Here is everything.", [{"tool": "list_products", "args": {}, "output": "[]"}])])
    assert not any(c["name"] == "verify_first" for c in browse)


def test_browse_and_order_through_the_real_mcp_server(tmp_path, seeded_store):
    db = fresh_copy(seeded_store, tmp_path / "s.db")
    model = ScriptedModel([
        ModelStep(output=[function_call("list_products", {}, call_id="c1")]),
        ModelStep(output=[assistant_message("Here is everything we sell. What would you like?")]),
        ModelStep(output=[function_call("verify_user", MAYA, call_id="c2")]),
        ModelStep(output=[assistant_message("2 Cotton Tees (M), $50.00, to your address on file, card. Shall I proceed?")]),
        ModelStep(output=[function_call("place_order", {"items": [{"variant_id": "P300-M", "quantity": 2}]}, call_id="c3")]),
        ModelStep(output=[assistant_message("Done. Your order is placed.")]),
    ])

    async def go():
        async with Conversation(db, tmp_path / "s.json", model=model) as c:
            turns = [await c.send(m) for m in ("Place an order for me, but first list all your items.", "I'm maya.lee@example.com, zip 94110. Two white tees, size M.", "Yes, please go ahead.")]
            return turns, c.history

    (t1, t2, t3), history = asyncio.run(go())
    # the trace keeps only the first 2000 characters of a tool output, so read the full output the model received
    raw = next(i["output"] for i in history if i.get("type") == "function_call_output" and i.get("call_id") == "c1")
    parts = raw if isinstance(raw, list) else [raw]                                   # MCP wraps text as [{"type": "text", "text": ...}]
    listing = json.loads("".join(p["text"] if isinstance(p, dict) else p for p in parts))
    assert len(listing) == 21 and all("variants" in p for p in listing)               # the whole catalog came back through MCP
    assert t3.tool_calls[0]["tool"] == "place_order" and not t3.tool_calls[0]["output"].startswith("ERROR")
    placed = json.loads(t3.tool_calls[0]["output"])
    assert placed["total_cents"] == 5000 and placed["status"] == "pending"
    conn = open_db(db)
    assert conn.execute("SELECT status FROM orders WHERE id = ?", (placed["order_id"],)).fetchone()[0] == "pending"
