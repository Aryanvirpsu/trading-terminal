import datetime as dt
import sys
from pathlib import Path

import pytest

for folder in ("src", "lab", "dashboard"):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / folder))

from paper import ch007_options as ch007
from paper import ch008_options as ch008
from paper import db, shadow_log

UTC = dt.timezone.utc


@pytest.fixture(autouse=True)
def _own_ledger(tmp_path, monkeypatch):
    original = db._DATA_DIR
    db.reset_for_tests(str(tmp_path))
    monkeypatch.setattr(shadow_log, "path", lambda: str(tmp_path / "shadow.db"))
    yield
    db.reset_for_tests(original)


def test_buys_a_passing_alternative_that_ch007_skips(monkeypatch):
    monkeypatch.setattr(ch007, "fetch_quote", lambda *a: {"bid": 0.80, "ask": 0.85, "last_trade_at": "x"})
    monkeypatch.setattr(ch007, "stock_price", lambda s: 100.0)
    now = dt.datetime.now(UTC).replace(year=2026, month=12, day=28, hour=15, minute=0, second=0, microsecond=0)

    def contract(strike, bid, ask):
        return {"strike": strike, "bid": bid, "ask": ask, "volume": 50, "open_interest": 500,
                "implied_volatility": 0.3, "expiry": "2027-01-15", "dte": 18, "quote_timestamp": now.isoformat()}

    class Clock(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return now

    monkeypatch.setattr(shadow_log.dt, "datetime", Clock)
    assert shadow_log.log_option_chain("VZ", 100.0, "LONG", [
        contract(99.0, 0.50, 0.99),        # closest, but the spread is too wide
        contract(100.0, 0.80, 0.85),       # first that passes
        contract(101.0, 0.60, 0.63),
    ], {"expiry": "2027-01-15", "strike": 99.0})

    c = db.connect()
    c.execute("INSERT INTO options_shadow (shadow_id,created_at,session_date,symbol,expiry,strike,option_type,max_loss,"
              "quality_eligible,stock_stop,stock_target) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
              ("a", (now + dt.timedelta(seconds=20)).isoformat(), "2026-12-28", "VZ", "2027-01-15", 99.0, "CALL",
               99.0, 0, 95.0, 110.0))
    c.commit()

    later = now + dt.timedelta(minutes=5)
    assert ch007.step(later)["opened"] == 0
    assert ch008.step(later) == {"opened": 1, "closed": 0, "errors": 0}
    with ch007.closing(ch007._con(ch008.NAME)) as con:
        assert con.execute("SELECT strike, entry_ask FROM trades").fetchone()[:] == (100.0, 0.85)
    assert ch008.report()["2026-W53"]["still_open"] == 1
    assert ch007.report() == {}
