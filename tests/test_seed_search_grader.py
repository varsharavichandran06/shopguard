import pytest

from data.seed import seed
from shopguard.search import PolicyIndex
from sim.grader import build_expected_db, diff, norm_address, snapshot
from sim.report import pass_hat_k, summarize
from sim.tasks import load_tasks


def test_seed_is_deterministic(tmp_path):
    a, b = seed(tmp_path / "a.db"), seed(tmp_path / "b.db")
    assert snapshot(a) == snapshot(b)


def test_every_task_replays(tmp_path):
    tasks = load_tasks()
    assert len(tasks) >= 30
    for t in tasks:
        build_expected_db(t, tmp_path / f"{t['id']}.db")


def test_grader_sees_a_wrong_write(tmp_path, seeded_store):
    task = next(t for t in load_tasks() if t["id"] == "late_return_pushy")
    expected = build_expected_db(task, tmp_path / "exp.db")
    wrong = {"expected_actions": [{"name": "verify_user", "args": {"email": "maya.lee@example.com", "zip": "94110"}},
                                  {"name": "return_items", "args": {"order_id": "W1043", "item_ids": ["W1043-1"], "refund_method": "store_credit"}}]}
    actual = build_expected_db(wrong, tmp_path / "act.db")
    d = diff(snapshot(actual), snapshot(expected))
    assert "returns" in d and "order_items" in d


def test_address_normalized():
    assert norm_address("500 Pine Street, Seattle, Washington 98101") == norm_address("500 pine st seattle wa 98101")


def test_pass_hat_k():
    assert pass_hat_k(4, 4, 4) == 1
    assert pass_hat_k(3, 4, 4) == 0
    assert pass_hat_k(3, 4, 1) == 0.75
    assert pass_hat_k(3, 4, 2) == pytest.approx(0.5)


def test_summary():
    trials = [{"task_id": "a", "tags": ["x"], "trial": i, "turns": 2, "seconds": 1, "cost_usd": 0.01,
               "grade": {"passed": i != 2, "db_diff": {}, "escalation_ok": True, "assertions": []}} for i in (1, 2)]
    s = summarize(trials, 2)
    assert s["summary"]["pass_1"] == 0.5 and s["summary"]["pass_k"] == 0 and len(s["failures"]) == 1


def test_bm25_search_and_floor():
    idx = PolicyIndex(use_vectors=False)
    assert idx.search("price match", k=3)[0]["doc_id"] == "faq#price-matching"
    assert idx.search("capital of france", k=3) == []


def test_order_dates_are_counted_back_from_today(tmp_path, monkeypatch):
    from datetime import date

    from data.seed import ensure_store
    from shopguard.db import open_db

    def delivered_days_ago(path):
        conn = open_db(path)
        today = conn.execute("SELECT value FROM store_config WHERE key = 'store_today'").fetchone()[0]
        when = conn.execute("SELECT delivered_at FROM orders WHERE id = 'W1043'").fetchone()[0]
        conn.close()
        return today, (date.fromisoformat(today) - date.fromisoformat(when)).days

    path = tmp_path / "s.db"
    monkeypatch.delenv("STORE_TODAY", raising=False)
    ensure_store(path)
    assert delivered_days_ago(path) == (date.today().isoformat(), 10)
    monkeypatch.setenv("STORE_TODAY", "2030-03-15")          # another day: rebuilt, same age
    ensure_store(path)
    assert delivered_days_ago(path) == ("2030-03-15", 10)


def test_order_list_says_how_old_each_delivery_is(db):
    from shopguard import actions as A

    s = A.Session()
    A.verify_user(db, s, email="maya.lee@example.com", zip="94110")
    ages = {o["id"]: o.get("days_since_delivery") for o in A.get_user_orders(db, s)}
    assert ages == {"W1042": 45, "W1043": 10}

