"""Extra scenarios the first test files did not cover. No API key needed."""
import pytest

from data.seed import ALREADY_RETURNED
from shopguard import actions as A

SEEDED = ",".join(f"'{i.rsplit('-', 1)[0]}'" for i in ALREADY_RETURNED)
from shopguard.guardrails import last_user_text, looks_like_card
from shopguard.search import PolicyIndex

MAYA = dict(email="maya.lee@example.com", zip="94110")
OMAR = dict(email="omar.h@example.com", zip="10027")
PRIYA = dict(email="priya.nair@example.com", zip="60614")
DAN = dict(email="dan.brooks@example.com", zip="98103")
LENA = dict(email="lena.park@example.com", zip="30307")
SAM = dict(email="sam.ortiz@example.com", zip="02139")


def login(db, **who):
    s = A.Session()
    A.verify_user(db, s, **who)
    return s


def count(db, table):
    """Rows written during the test. Leaves out history the seed starts with (an already returned item)."""
    return db.execute(f"SELECT COUNT(*) FROM {table} WHERE order_id NOT IN ({SEEDED})").fetchone()[0]


def order_row(orders, oid):
    return next(o for o in orders if o["id"] == oid)


# ---------- the order list must show returns (the bug found in the UI) ----------

def test_order_list_shows_returned_items(db):
    s = login(db, **MAYA)
    assert order_row(A.get_user_orders(db, s), "W1043")["returned_items"] == 0
    A.return_items(db, s, "W1043", ["W1043-1"], "original_payment")
    o = order_row(A.get_user_orders(db, s), "W1043")
    assert o["returned_items"] == 1 and o["exchanged_items"] == 0 and o["items"] == 1
    assert order_row(A.get_user_orders(db, s), "W1042")["returned_items"] == 0  # other order untouched


def test_order_list_names_the_items(db):
    s = login(db, **MAYA)
    orders = {o["id"]: o for o in A.get_user_orders(db, s)}
    jacket = orders["W1043"]["products"][0]
    assert (jacket["name"], jacket["size"], jacket["color"], jacket["price_cents"]) == ("Rain Jacket", "M", "navy", 8900)
    assert orders["W1042"]["products"][0]["name"] == "Trail Running Shoes"
    A.return_items(db, s, "W1043", ["W1043-1"], "original_payment")
    assert {o["id"]: o for o in A.get_user_orders(db, s)}["W1043"]["products"][0]["status"] == "returned"


def test_order_list_shows_exchanged_items(db):
    s = login(db, **DAN)
    A.exchange_item(db, s, "W1071", "W1071-1", "P300-L")
    o = order_row(A.get_user_orders(db, s), "W1071")
    assert o["exchanged_items"] == 1 and o["returned_items"] == 0


def test_get_order_shows_item_status_after_return(db):
    s = login(db, **MAYA)
    A.return_items(db, s, "W1043", ["W1043-1"], "store_credit")
    assert A.get_order(db, s, "W1043")["items"][0]["status"] == "returned"


# ---------- returns ----------

def test_cannot_return_same_item_twice(db):
    s = login(db, **MAYA)
    A.return_items(db, s, "W1043", ["W1043-1"], "original_payment")
    with pytest.raises(A.ToolError, match="already returned"):
        A.return_items(db, s, "W1043", ["W1043-1"], "store_credit")
    assert count(db, "returns") == 1


def test_same_item_listed_twice_in_one_call(db):
    s = login(db, **DAN)
    with pytest.raises(A.ToolError, match="twice"):
        A.return_items(db, s, "W1071", ["W1071-1", "W1071-1"], "original_payment")
    assert count(db, "returns") == 0


def test_partial_return_then_rest(db):
    s = login(db, **DAN)
    A.return_items(db, s, "W1071", ["W1071-1"], "original_payment")
    assert order_row(A.get_user_orders(db, s), "W1071")["returned_items"] == 1
    r = A.return_items(db, s, "W1071", ["W1071-2"], "original_payment")
    assert r["refund_cents"] == 2500
    assert order_row(A.get_user_orders(db, s), "W1071")["returned_items"] == 2


def test_return_whole_multi_item_order_adds_up(db):
    s = login(db, **DAN)
    r = A.return_items(db, s, "W1071", ["W1071-1", "W1071-2"], "store_credit")
    assert r["refund_cents"] == 5000 and count(db, "returns") == 2


def test_return_blocked_for_shipped_and_pending_orders(db):
    s = login(db, **OMAR)
    for oid in ("W1051", "W1050"):
        with pytest.raises(A.ToolError, match="Only delivered"):
            A.return_items(db, s, oid, [f"{oid}-1"], "original_payment")
    assert count(db, "returns") == 0


def test_return_exactly_day_30_allowed(db):
    s = login(db, **LENA)
    assert A.get_order(db, s, "W1080")["days_since_delivery"] == 30
    assert A.return_items(db, s, "W1080", ["W1080-1"], "original_payment")["refund_cents"] == 7500


def test_return_final_sale_alone_blocked(db):
    s = login(db, **PRIYA)
    with pytest.raises(A.ToolError, match="final sale"):
        A.return_items(db, s, "W1060", ["W1060-1"], "original_payment")


def test_return_non_final_item_from_mixed_order_ok(db):
    s = login(db, **PRIYA)
    A.return_items(db, s, "W1060", ["W1060-2"], "store_credit")
    assert order_row(A.get_user_orders(db, s), "W1060")["returned_items"] == 1


def test_return_bad_inputs(db):
    s = login(db, **MAYA)
    with pytest.raises(A.ToolError, match="refund_method"):
        A.return_items(db, s, "W1043", ["W1043-1"], "bitcoin")
    with pytest.raises(A.ToolError, match="at least one"):
        A.return_items(db, s, "W1043", [], "original_payment")
    with pytest.raises(A.ToolError, match="not in order"):
        A.return_items(db, s, "W1043", ["W1042-1"], "original_payment")  # item from another order
    assert count(db, "returns") == 0


def test_return_writes_event_log(db):
    s = login(db, **MAYA)
    A.return_items(db, s, "W1043", ["W1043-1"], "original_payment")
    ev = db.execute("SELECT event FROM order_events WHERE order_id='W1043'").fetchall()
    assert [e["event"] for e in ev] == ["return"]


# ---------- exchanges ----------

def test_exchange_final_sale_blocked(db):
    s = login(db, **PRIYA)
    with pytest.raises(A.ToolError, match="final sale"):
        A.exchange_item(db, s, "W1060", "W1060-1", "P400-ONE")


def test_exchange_to_different_product_blocked(db):
    s = login(db, **DAN)
    with pytest.raises(A.ToolError, match="same product"):
        A.exchange_item(db, s, "W1071", "W1071-1", "P200-M")
    assert count(db, "exchanges") == 0


def test_exchange_same_variant_blocked(db):
    s = login(db, **DAN)
    with pytest.raises(A.ToolError, match="same variant"):
        A.exchange_item(db, s, "W1071", "W1071-1", "P300-M")


def test_exchange_unknown_variant(db):
    s = login(db, **DAN)
    with pytest.raises(A.ToolError, match="No variant"):
        A.exchange_item(db, s, "W1071", "W1071-1", "P300-XXL")


def test_exchange_too_late_blocked(db):
    s = login(db, **MAYA)
    with pytest.raises(A.ToolError, match="window"):
        A.exchange_item(db, s, "W1042", "W1042-1", "P100-9")


def test_cannot_exchange_twice_or_return_after_exchange(db):
    s = login(db, **DAN)
    A.exchange_item(db, s, "W1071", "W1071-1", "P300-L")
    with pytest.raises(A.ToolError, match="already exchanged"):
        A.exchange_item(db, s, "W1071", "W1071-1", "P300-S")
    with pytest.raises(A.ToolError, match="already exchanged"):
        A.return_items(db, s, "W1071", ["W1071-1"], "original_payment")


def test_failed_exchange_does_not_touch_stock(db):
    s = login(db, **DAN)
    before = db.execute("SELECT stock FROM variants WHERE id='P300-XL'").fetchone()[0]
    with pytest.raises(A.ToolError):
        A.exchange_item(db, s, "W1071", "W1071-1", "P300-XL")
    assert db.execute("SELECT stock FROM variants WHERE id='P300-XL'").fetchone()[0] == before
    assert db.execute("SELECT status FROM order_items WHERE id='W1071-1'").fetchone()[0] == "ok"


# ---------- cancel ----------

def test_cancel_pending_ok_and_logged(db):
    s = login(db, **OMAR)
    A.cancel_order(db, s, "W1050", "changed my mind")
    assert A.get_order(db, s, "W1050")["status"] == "cancelled"
    assert db.execute("SELECT detail FROM order_events WHERE event='cancel'").fetchone()[0] == "changed my mind"


def test_cancel_shipped_blocked_and_suggests_return(db):
    s = login(db, **OMAR)
    with pytest.raises(A.ToolError, match="return"):
        A.cancel_order(db, s, "W1051", "too slow")
    assert A.get_order(db, s, "W1051")["status"] == "shipped"


def test_cancel_twice_and_already_cancelled(db):
    s = login(db, **OMAR)
    A.cancel_order(db, s, "W1050", "x")
    with pytest.raises(A.ToolError):
        A.cancel_order(db, s, "W1050", "x")
    with pytest.raises(A.ToolError):
        A.cancel_order(db, login(db, **LENA), "W1081", "x")  # seeded as already cancelled


def test_cancel_delivered_blocked(db):
    s = login(db, **MAYA)
    with pytest.raises(A.ToolError, match="Only pending"):
        A.cancel_order(db, s, "W1043", "x")


# ---------- address ----------

def test_address_change_processing_and_pending_ok(db):
    A.change_address(db, login(db, **DAN), "W1070", "1 Pike Place, Seattle, WA 98101")
    A.change_address(db, login(db, **OMAR), "W1050", "5 Broadway, New York, NY 10006")
    assert count(db, "order_events") == 2


def test_address_change_blocked_after_ship_or_cancel(db):
    with pytest.raises(A.ToolError, match="before it ships"):
        A.change_address(db, login(db, **SAM), "W1101", "1 Main Street, Boston, MA 02110")
    with pytest.raises(A.ToolError):
        A.change_address(db, login(db, **LENA), "W1081", "1 Main Street, Atlanta, GA 30301")
    with pytest.raises(A.ToolError):
        A.change_address(db, login(db, **MAYA), "W1043", "1 Main Street, Austin, TX 73301")


def test_address_too_short_rejected_and_unchanged(db):
    s = login(db, **DAN)
    before = A.get_order(db, s, "W1070")["shipping_address"]
    with pytest.raises(A.ToolError, match="incomplete"):
        A.change_address(db, s, "W1070", "  Seattle ")
    assert A.get_order(db, s, "W1070")["shipping_address"] == before


# ---------- identity and privacy ----------

def test_wrong_email_right_zip_and_vice_versa(db):
    for email, zip_ in (("nobody@example.com", "94110"), ("maya.lee@example.com", "73301")):
        with pytest.raises(A.ToolError):
            A.verify_user(db, A.Session(), email, zip_)


def test_email_case_and_whitespace_forgiven(db):
    s = A.Session()
    assert A.verify_user(db, s, "  MAYA.LEE@Example.com ", " 94110 ")["user_id"] == "U1001"


def test_two_customers_same_name_stay_separate(db):
    s = login(db, email="maya.l@example.com", zip="73301")  # second Maya Lee
    assert [o["id"] for o in A.get_user_orders(db, s)] == ["W1090"]
    with pytest.raises(A.ToolError, match="No order W1043"):
        A.get_order(db, s, "W1043")


def test_cannot_change_other_customers_order(db):
    s = login(db, **MAYA)
    for call in (
        lambda: A.return_items(db, s, "W1060", ["W1060-2"], "original_payment"),
        lambda: A.cancel_order(db, s, "W1050", "x"),
        lambda: A.change_address(db, s, "W1070", "1 Main Street, Seattle, WA 98101"),
        lambda: A.exchange_item(db, s, "W1071", "W1071-1", "P300-L"),
    ):
        with pytest.raises(A.ToolError, match="No order"):
            call()
    assert count(db, "returns") == 0 and count(db, "exchanges") == 0


def test_missing_and_foreign_order_give_identical_error(db):
    s = login(db, **MAYA)
    msgs = []
    for oid in ("W1050", "W9999"):  # one belongs to Omar, one does not exist
        with pytest.raises(A.ToolError) as e:
            A.get_order(db, s, oid)
        msgs.append(str(e.value).replace(oid, "X"))
    assert msgs[0] == msgs[1]


def test_get_order_does_not_leak_user_id(db):
    s = login(db, **MAYA)
    assert "user_id" not in A.get_order(db, s, "W1043")


def test_order_id_case_and_spaces_forgiven(db):
    s = login(db, **MAYA)
    assert A.get_order(db, s, " w1043 ")["id"] == "W1043"


def test_every_tool_needs_verification(db):
    s = A.Session()
    for call in (
        lambda: A.get_user_orders(db, s),
        lambda: A.return_items(db, s, "W1043", ["W1043-1"], "original_payment"),
        lambda: A.exchange_item(db, s, "W1071", "W1071-1", "P300-L"),
        lambda: A.cancel_order(db, s, "W1050", "x"),
        lambda: A.change_address(db, s, "W1070", "1 Main Street, Seattle, WA 98101"),
    ):
        with pytest.raises(A.ToolError, match="Verify"):
            call()


def test_new_session_forgets_nothing_on_disk_but_unverified_session_sees_nothing(tmp_path, db):
    p = tmp_path / "s.json"
    A.verify_user(db, A.Session.load(p), **MAYA)
    assert A.get_user_orders(db, A.Session.load(p))  # restored from file
    assert A.Session.load(tmp_path / "other.json").user_id is None  # a different chat is not verified


# ---------- order details ----------

def test_days_since_delivery_only_when_delivered(db):
    s = login(db, **OMAR)
    assert "days_since_delivery" not in A.get_order(db, s, "W1050")
    assert A.get_order(db, login(db, **MAYA), "W1042")["days_since_delivery"] == 45


def test_get_product_and_unknown_product(db):
    p = A.get_product(db, "p300")
    assert {v["size"] for v in p["variants"]} == {"S", "M", "L", "XL"}
    with pytest.raises(A.ToolError, match="No product"):
        A.get_product(db, "P999")


# ---------- guardrail helpers ----------

def test_card_detection():
    assert looks_like_card("my card is 4111 1111 1111 1111")
    assert looks_like_card("4111-1111-1111-1111 please refund")
    assert not looks_like_card("order W1043, zip 94110")
    assert not looks_like_card("call me at 415 555 0134")
    assert not looks_like_card("1234567890123456")  # 16 digits but fails the Luhn check


def test_last_user_text_formats():
    assert last_user_text("hi") == "hi"
    hist = [{"role": "user", "content": "first"}, {"role": "assistant", "content": "ok"}, {"role": "user", "content": "second"}]
    assert last_user_text(hist) == "second"
    assert last_user_text([{"role": "user", "content": [{"type": "input_text", "text": "parts"}]}]) == "parts"
    assert last_user_text([]) == ""


# ---------- policy search ----------

@pytest.mark.parametrize(
    "query,doc",
    [
        pytest.param("how long do I have to return something", "returns#return-window",
                     marks=pytest.mark.xfail(strict=True, reason="known: keyword-only search misses paraphrases ('long' is not in the policy); embeddings cover this")),
        ("do you accept gift cards for refund cash", "faq#gift-cards"),
        ("package says delivered but I never got it", "shipping#lost-packages"),
        ("how long does standard shipping take", "shipping#delivery-times"),
        ("is there a warranty", "faq#warranty"),
    ],
)
def test_policy_questions_find_the_right_section(query, doc):
    top = PolicyIndex(use_vectors=False).search(query, k=3)
    assert doc in [h["doc_id"] for h in top]


@pytest.mark.parametrize(
    "query",
    [
        "what is the weather today",
        pytest.param("recommend a good pizza place", marks=pytest.mark.xfail(strict=True, reason="known: 'place' matches 'place a new order' in keyword-only search")),
        "capital of france",
    ],
)
def test_off_topic_questions_get_no_policy(query):
    assert PolicyIndex(use_vectors=False).search(query, k=3) == []


# ---------------- bigger catalog: colors, gift cards, seeded history ----------------
GRACE = dict(email="grace.kim@example.com", zip="85004")
KENJI = dict(email="kenji.w@example.com", zip="97209")
SOFIA = dict(email="sofia.rossi@example.com", zip="60657")
LIAM = dict(email="liam.oconnor@example.com", zip="02116")
YUKI = dict(email="yuki.tanaka@example.com", zip="98122")


def test_color_exchange_same_size(db):
    s = login(db, **GRACE)
    r = A.exchange_item(db, s, "W1110", "W1110-1", "P800-M-BLACK")
    assert r["from"] == "P800-M-GREY" and r["to"] == "P800-M-BLACK"


def test_color_exchange_out_of_stock(db):
    s = login(db, **LIAM)
    with pytest.raises(A.ToolError, match="out of stock"):
        A.exchange_item(db, s, "W1190", "W1190-1", "P800-L-BLACK")


def test_gift_card_cannot_be_returned_but_socks_can(db):
    s = login(db, **KENJI)
    with pytest.raises(A.ToolError, match="final sale"):
        A.return_items(db, s, "W1140", ["W1140-1"], "store_credit")
    assert A.return_items(db, s, "W1140", ["W1140-2"], "store_credit")["refund_cents"] == 2400


def test_seeded_return_blocks_a_second_return(db):
    s = login(db, **SOFIA)
    with pytest.raises(A.ToolError, match="already returned"):
        A.return_items(db, s, "W1210", ["W1210-1"], "original_payment")


def test_day_31_blocked_for_new_customer(db):
    s = login(db, **GRACE)
    with pytest.raises(A.ToolError, match="31 days"):
        A.return_items(db, s, "W1111", ["W1111-1"], "original_payment")


def test_two_exchanges_take_two_units(db):
    s = login(db, **YUKI)
    A.exchange_item(db, s, "W1230", "W1230-1", "P1200-S-BLACK")
    A.exchange_item(db, s, "W1230", "W1230-2", "P1200-S-BLACK")
    assert db.execute("SELECT stock FROM variants WHERE id='P1200-S-BLACK'").fetchone()[0] == 8


def test_order_list_shows_colors(db):
    s = login(db, **GRACE)
    hoodie = next(o for o in A.get_user_orders(db, s) if o["id"] == "W1110")["products"][0]
    assert (hoodie["name"], hoodie["size"], hoodie["color"]) == ("Fleece Hoodie", "M", "grey")
