import datetime as dt
import sys
from pathlib import Path

import pytest

for folder in ("src", "lab", "dashboard"):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / folder))

from edge import data, recorder, registry, replay, report, signals, stats
from paper import db

UTC = dt.timezone.utc


@pytest.fixture(autouse=True)
def _own_ledger(tmp_path):
    original = db._DATA_DIR
    db.reset_for_tests(str(tmp_path))
    db.connect()
    yield
    db.reset_for_tests(original)


def at(day, hour, minute=0):
    return dt.datetime(2026, 12, day, hour, minute, tzinfo=UTC)


def bar(start, o, h, l, c):
    return {"start": start, "end": start + dt.timedelta(minutes=5), "o": o, "h": h, "l": l, "c": c}


def test_replay_ignores_the_past_and_assumes_stop_before_target():
    bars = [bar(at(28, 14, 30), 100, 120, 80, 100),          # before entry: must not count
            bar(at(28, 15), 100, 111, 94, 100)]              # both levels in one bar
    r = replay.stock_exit(100, 95, 110, at(28, 15), bars, replay.STOCK_POLICIES["current"], 0.0)
    assert r["why"] == "stop" and r["r"] == -1.0 and r["ambiguous"]


def test_replay_fills_a_gap_at_the_open_and_refuses_missing_sessions():
    gap = [bar(at(28, 15), 100, 101, 99, 100), bar(at(29, 14, 30), 90, 91, 89, 90)]
    r = replay.stock_exit(100, 95, 110, at(28, 15), gap, replay.STOCK_POLICIES["current"], 0.0)
    assert r["r"] == -2.0
    hole = [gap[0], bar(at(31, 14, 30), 120, 121, 119, 120)]
    assert replay.stock_exit(100, 95, 110, at(28, 15), hole, replay.STOCK_POLICIES["current"], 0.0) is None


def quote(t, bid, ask, underlying=100.0):
    return {"ts": t.isoformat(), "bid": bid, "ask": ask, "underlying": underlying, "side": "CALL"}


WATCH = {"created_at": at(28, 15).isoformat(), "stop": 95.0, "target": 110.0, "underlying": 100.0}


def test_option_exit_uses_recorded_quotes_only():
    quotes = [quote(at(28, 14, 45), 0.1, 0.2), quote(at(28, 15), 0.80, 0.90), quote(at(28, 16), None, None, 94.0),
              quote(at(28, 16, 15), 0.40, 0.50, 96.0)]
    r = replay.option_exit(WATCH, "2027-01-15", quotes, replay.OPTION_POLICIES["current"])
    assert (r["why"], r["entry_ask"], r["exit_bid"], r["net"]) == ("stock_stop", 0.90, 0.40, -50.1)
    bad = replay.option_exit(WATCH, "2027-01-15", quotes, replay.OPTION_POLICIES["current"], "pessimistic")
    assert bad["net"] == -52.1
    assert replay.option_exit(WATCH, "2027-01-15", quotes[:2], replay.OPTION_POLICIES["current"])["status"] == "open"
    lost = quotes[:2] + [quote(at(31, 14, 30) + dt.timedelta(days=4), 0.5, 0.6)]          # first later quote is long after the deadline
    assert replay.option_exit(WATCH, "2027-01-15", lost, replay.OPTION_POLICIES["current"])["status"] == "indeterminate"
    late = [quote(at(28, 18), 0.8, 0.9)]
    assert replay.option_exit(WATCH, "2027-01-15", late, replay.OPTION_POLICIES["current"])["status"] == "indeterminate"


def test_signal_outcomes_look_forward_only():
    bars = [{"day": d, "o": c, "h": c + 1, "l": c - 1, "c": c} for d, c in
            (("2026-12-28", 100.0), ("2026-12-29", 102.0), ("2026-12-30", 101.0))]
    e = {"created_at": at(28, 15).isoformat(), "entry": 100.0, "session_date": "2026-12-28"}
    five = [bar(at(28, 14, 55), 90, 90, 90, 90), bar(at(28, 15), 100, 101, 99, 100)]
    out = signals.outcome({**e, "entry": 99.7}, bars, five, {"spy": bars})
    assert out["ref"] == 100                        # first trade after the signal, not the ledger's entry field
    assert round(out["1d"], 4) == 0.02 and out["1d_vs_spy"] == 0 and out["3d"] is None and "mfe" not in out


def test_gates_need_forward_sample_and_weeks():
    few = [("2026-12-28", 5.0)] * 10
    assert stats.gate_status(few)["status"] == "Collecting data" and not stats.gate_status(few)["gates"]["C"]
    assert stats.bootstrap(few) is None                                  # one week is not an interval
    days = [(dt.date(2026, 12, 28) + dt.timedelta(weeks=i % 12)).isoformat() for i in range(120)]
    losing = stats.gate_status([(d, -5.0 + (i % 3)) for i, d in enumerate(days)])
    assert losing["status"] == "Failing" and not losing["gates"]["B"]


class Fake:
    def __init__(self):
        self.bid = 0.8

    def expiries(self, symbol):
        return ["2027-01-02", "2027-01-08", "2027-01-15", "2027-02-05"]

    def chain(self, symbol, expiry):
        rows = [{"side": "CALL", "strike": k, "bid": self.bid, "ask": self.bid + 0.05, "last": self.bid,
                 "volume": 100, "open_interest": 1000, "iv": 0.3} for k in (90.0, 99.0, 100.0, 101.0, 120.0)]
        return {"underlying": 100.0, "rows": rows, "quote_time": at(28, 15).isoformat()}


def test_recorder_to_report(monkeypatch):
    c = db.connect()
    c.execute("INSERT INTO signals (signal_id,created_at,session_date,symbol,action,entry,stop,target,market_regime,strategy) "
              "VALUES ('s1',?,?,?,?,?,?,?,?,'liquid_momentum')", (at(28, 15).isoformat(), "2026-12-28", "AAA", "TRADEABLE", 100.0, 95.0,
                                                110.0, "RISK-ON"))
    c.commit()
    fake = Fake()
    first = recorder.step(at(28, 15, 5), fake, pause=0)
    assert first["watched"] == 1 and first["requested"] == 4 and first["errors"] == 0
    assert recorder.step(at(28, 15, 10), fake, pause=0)["requested"] == 0          # every 15 minutes
    fake.bid = 0.4
    assert recorder.step(at(28, 15, 25), fake, pause=0)["requested"] == 4
    strikes = {r["strike"] for r in data.rows(("research", "research.db"), "SELECT strike FROM watch_contracts")}
    assert strikes == {99.0, 100.0, 101.0}                      # one in the money, out to 7%

    monkeypatch.setattr(data, "fetch_daily", lambda s, start: [(s, "2026-12-23", 100, 101, 99, 100)])
    r = report.build(now=at(28, 21, 30))
    assert r["watched_events"] == 1 and set(r["ch010"]) == {"1-7", "8-14", "15-30", "31-60"}
    assert r["ch009"]["events"] == 1 and r["ch012"]["all"]["n"] == 0 and len(r["answers"]) == 8
    assert "Shadow and paper only" in report.markdown(r)
    assert [x["id"] for x in r["status"]] == sorted(registry.EXPERIMENTS)
    assert {x["status"] for x in r["status"][:5]} == {"Collecting data"}


def test_registry_is_fingerprinted():
    assert set(registry.EXPERIMENTS) == {f"CH-0{n}" for n in ("07", "08", "09", "10", "11", "12")}
    assert len(registry.fingerprint()) == 12
