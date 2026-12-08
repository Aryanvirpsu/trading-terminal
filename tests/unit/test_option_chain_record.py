import datetime as dt
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for folder in ("lab", "dashboard", "src"):
    sys.path.insert(0, str(ROOT / folder))

from paper import shadow_log
from tradingview_mcp.core.services import strategy_service as ss


def _chain(monkeypatch):
    expiry = (dt.date.today() + dt.timedelta(days=20)).isoformat()

    def c(strike, bid, ask, oi=500):
        return {"strike": strike, "bid": bid, "ask": ask, "last_price": ask, "volume": 20,
                "open_interest": oi, "implied_volatility": 0.3}

    calls = [c(50.0, 40.0, 41.0),           # deep ITM: outside the window
             c(100.0, 0.50, 1.50),          # looked at, spread too wide
             c(101.0, 0.90, 1.00),          # picked
             c(102.0, 0.60, 0.65),          # looked at, not picked
             c(130.0, 0.10, 0.11)]          # too far OTM
    monkeypatch.setattr(ss, "get_options_chain", lambda s, e=None: {
        "available_expiries": [expiry], "calls": calls, "puts": []})


def test_recording_contracts_does_not_change_the_pick(monkeypatch, tmp_path):
    _chain(monkeypatch)
    monkeypatch.setattr(shadow_log, "path", lambda: str(tmp_path / "shadow.db"))
    seen = []
    plain = ss._pick_option_idea("AAA", 100.0, 500.0)
    recorded = ss._pick_option_idea("AAA", 100.0, 500.0, seen=seen)
    assert recorded == plain and plain["strike"] == 101.0
    assert [r["strike"] for r in seen] == [100.0, 101.0, 102.0]

    assert shadow_log.log_option_chain("AAA", 100.0, "LONG", seen, recorded)
    con = sqlite3.connect(tmp_path / "shadow.db")
    assert con.execute("select strike, picked from shadow_option_chain order by strike").fetchall() == [
        (100.0, 0), (101.0, 1), (102.0, 0)]


def test_a_logging_failure_never_raises(monkeypatch):
    monkeypatch.setattr(shadow_log, "path", lambda: "\0")
    assert shadow_log.log_option_chain("AAA", 100.0, "LONG", [{"strike": 1}], None) is False
