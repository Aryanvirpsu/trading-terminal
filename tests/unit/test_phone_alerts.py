import sys
from pathlib import Path

import pytest

for folder in ("src", "lab"):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / folder))

from paper import alerts


@pytest.fixture(autouse=True)
def _own_ledger(tmp_path):
    original = alerts.db._DATA_DIR
    alerts.db.reset_for_tests(str(tmp_path))
    yield
    alerts.db.reset_for_tests(original)


def test_alerts_only_new_fills_and_retries_failures(monkeypatch):
    fills = [{"n": 5, "quantity": 2.0, "price": 39.3, "symbol": "CMG", "side": "SELL", "intent": "exit_target"}]
    monkeypatch.setattr(alerts, "topic", lambda: "t")
    monkeypatch.setattr(alerts.db, "query_one", lambda *a: {"n": 4})
    monkeypatch.setattr(alerts.db, "query", lambda sql, p: [f for f in fills if f["n"] > p[0]])
    sent, state = [], {}
    assert alerts.notify_new_fills(state) == 0 and state["alert_rowid"] == 4     # no history blast

    def boom(_):
        raise OSError("offline")
    monkeypatch.setattr(alerts, "send", boom)
    with pytest.raises(OSError):
        alerts.notify_new_fills(state)
    assert state["alert_rowid"] == 4                                              # not lost

    monkeypatch.setattr(alerts, "send", sent.append)
    assert alerts.notify_new_fills(state) == 1 and alerts.notify_new_fills(state) == 0
    assert sent == ["PAPER SOLD at target: CMG 2 @ $39.30"]


def test_off_without_topic(monkeypatch):
    monkeypatch.setattr(alerts, "topic", lambda: "")
    state = {"alert_rowid": 3}
    assert alerts.notify_new_fills(state) == 0 and state == {}


def test_queries_match_the_real_ledger_schema(monkeypatch):
    db = alerts.db
    monkeypatch.setattr(alerts, "topic", lambda: "t")
    sent, state = [], {}
    monkeypatch.setattr(alerts, "send", sent.append)
    alerts.notify_new_fills(state)
    c = db.connect()
    c.execute("INSERT INTO orders (order_id,created_at,session_date,symbol,side,order_type,quantity,status,intent) "
              "VALUES ('o1','t','d','APD','BUY','MARKET',0.5,'filled','entry')")
    c.execute("INSERT INTO fills (fill_id,order_id,filled_at,quantity,price) VALUES ('f1','o1','t',0.5,320.17)")
    c.execute("INSERT INTO positions (position_id,symbol,opened_at,quantity,avg_entry,stop,target,status) "
              "VALUES ('p1','APD','t',0.5,320.17,309.41,340.73,'open')")
    c.commit()
    assert alerts.notify_new_fills(state) == 1
    assert sent == ["PAPER BOUGHT: APD 0.5 @ $320.17 | stop $309.41, target $340.73"]


def test_startup_sets_the_baseline_so_first_pass_fills_are_sent(monkeypatch, tmp_path):
    from paper import runtime
    monkeypatch.setattr(alerts, "topic", lambda: "t")
    r = runtime.Runtime(state_path=str(tmp_path / "state.json"))
    r.startup()
    assert r.state["alert_rowid"] == 0
