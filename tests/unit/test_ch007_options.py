import datetime as dt
import sys
from pathlib import Path

import pytest

for folder in ("src", "lab"):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / folder))

from paper import ch007_options as ch

UTC = dt.timezone.utc


@pytest.fixture(autouse=True)
def _own_ledger(tmp_path):
    original = ch.db._DATA_DIR
    ch.db.reset_for_tests(str(tmp_path))
    yield
    ch.db.reset_for_tests(original)


def _log(db, sid, at, symbol="UPS", cost=97.0, quality=1):
    c = db.connect()
    c.execute("INSERT INTO options_shadow (shadow_id,created_at,session_date,symbol,expiry,strike,option_type,max_loss,"
              "ev_after_costs,quality_eligible,stock_stop,stock_target) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
              (sid, at.isoformat(), at.date().isoformat(), symbol, "2026-12-18", 120.0, "CALL", cost, 3.0, quality, 110.0, 130.0))
    c.commit()


def test_buy_at_ask_sell_at_bid_and_weekly_report(monkeypatch):
    quote, price = {"bid": 0.80, "ask": 0.90, "last_trade_at": "x"}, {"v": 120.0}
    monkeypatch.setattr(ch, "fetch_quote", lambda *a: dict(quote))
    monkeypatch.setattr(ch, "stock_price", lambda s: price["v"])
    monday = dt.datetime(2026, 12, 7, 15, 0, tzinfo=UTC)
    _log(ch.db, "a", monday)
    _log(ch.db, "dear", monday, symbol="DIS", cost=101.0)
    _log(ch.db, "bad", monday, symbol="T", quality=0)
    assert ch.step(monday + dt.timedelta(minutes=5)) == {"opened": 1, "closed": 0, "errors": 0}
    assert ch.step(monday + dt.timedelta(minutes=10))["opened"] == 0           # one per stock, row used once
    quote.update(bid=1.50, ask=1.60)
    price["v"] = 131.0
    assert ch.step(monday + dt.timedelta(minutes=15))["closed"] == 1
    week = ch.report()["2026-W50"]
    assert week["net_pnl"] == 59.9 and week["peak_premium_tied_up"] == 90.0   # (1.50-0.90)*100 - 0.10


def test_friday_time_exit_waits_for_a_usable_quote(monkeypatch):
    monkeypatch.setattr(ch, "stock_price", lambda s: 120.0)
    monkeypatch.setattr(ch, "fetch_quote", lambda *a: {"bid": 0.5, "ask": 0.6, "last_trade_at": "x"})
    monday = dt.datetime(2026, 12, 7, 15, 0, tzinfo=UTC)
    _log(ch.db, "a", monday)
    ch.step(monday)
    friday = dt.datetime(2026, 12, 11, 20, 45, tzinfo=UTC)                     # 15:45 ET
    assert ch.step(friday - dt.timedelta(minutes=5))["closed"] == 0
    monkeypatch.setattr(ch, "fetch_quote", lambda *a: None)
    assert ch.step(friday)["closed"] == 0
    monkeypatch.setattr(ch, "fetch_quote", lambda *a: {"bid": 0.0, "ask": 0.05, "last_trade_at": "x"})
    assert ch.step(friday + dt.timedelta(minutes=5))["closed"] == 1
    assert ch.report()["2026-W50"]["worst_trade"] == -60.1


def test_puts_reverse_stop_and_target():
    assert ch.hit(131, 130, 110) == "stock_stop" and ch.hit(109, 130, 110) == "stock_target"
