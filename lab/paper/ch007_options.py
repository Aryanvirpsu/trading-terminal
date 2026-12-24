"""CH-007 shadow options challenger. Rules: experiments/ch007_options_shadow/PREREG.md.

Reads the Champion's options_shadow log; writes only its own database. Never places an order.
Weekly report (from the lab/ directory): python -m paper.ch007_options
"""
from __future__ import annotations

import datetime as dt
import math
import os
import sqlite3
from contextlib import closing
from typing import Any, Dict, List, Optional, Tuple

from . import db
from . import market_calendar as cal

START = "2026-12-07"
MAX_COST = 100.0
FEE = 0.05                      # per contract per side
ENTRY_WINDOW_S = 900


def _con(name: str = "ch007_options.db") -> sqlite3.Connection:
    d = os.path.join(db._DATA_DIR, "shadow")
    os.makedirs(d, exist_ok=True)
    c = sqlite3.connect(os.path.join(d, name), timeout=5)
    c.row_factory = sqlite3.Row
    c.execute("""CREATE TABLE IF NOT EXISTS trades (
        shadow_id TEXT PRIMARY KEY, symbol TEXT, expiry TEXT, strike REAL, option_type TEXT,
        stock_stop REAL, stock_target REAL, ev REAL,
        opened_at TEXT, entry_bid REAL, entry_ask REAL, last_trade_at TEXT, deadline TEXT,
        closed_at TEXT, exit_bid REAL, exit_ask REAL, exit_reason TEXT, pnl REAL)""")
    return c


def fetch_quote(symbol: str, expiry: str, strike: float, option_type: str) -> Optional[Dict[str, Any]]:
    """Displayed bid/ask for one contract, or None. A zero bid is real only while an ask is shown."""
    import yfinance as yf
    chain = yf.Ticker(symbol).option_chain(expiry)
    df = chain.calls if option_type.upper().startswith("C") else chain.puts
    rows = df[df["strike"] == float(strike)]
    if len(rows) != 1:
        return None
    r = rows.iloc[0]
    bid, ask = float(r["bid"]), float(r["ask"])
    if not (math.isfinite(bid) and math.isfinite(ask) and ask > 0 and 0 <= bid <= ask):
        return None
    return {"bid": bid, "ask": ask, "last_trade_at": str(r["lastTradeDate"])}


def stock_price(symbol: str) -> Optional[float]:
    from . import workflow
    q = workflow.quote_for(symbol)
    return q.last if q else None


def deadline(opened: dt.datetime, expiry: str) -> dt.datetime:
    """15 minutes before the close of the week's last trading day, or of expiry if earlier."""
    day = opened.astimezone(cal.ET).date()
    friday = day + dt.timedelta(days=4 - day.weekday())
    last = min(friday, dt.date.fromisoformat(expiry))
    while cal.session(last) is None:
        last -= dt.timedelta(days=1)
    return cal.session(last)[1] - dt.timedelta(minutes=15)


def hit(price: float, stop: float, target: float) -> Optional[str]:
    up = target > stop                              # puts have the target below the stop
    if (price <= stop) if up else (price >= stop):
        return "stock_stop"
    if (price >= target) if up else (price <= target):
        return "stock_target"
    return None


def _logged(today: str) -> List[Any]:
    return db.query("SELECT shadow_id, symbol, expiry, strike, option_type, stock_stop, stock_target, "
                    "ev_after_costs, created_at, session_date FROM options_shadow WHERE quality_eligible=1 "
                    "AND max_loss<=? AND session_date>=? AND session_date=? ORDER BY created_at DESC",
                    (MAX_COST, START, today))


def step(now: Optional[dt.datetime] = None, name: str = "ch007_options.db",
         candidates=_logged) -> Dict[str, int]:
    """`name` and `candidates` let another challenger share the entry and exit rules with its own database."""
    now = now or dt.datetime.now(dt.timezone.utc)
    out = {"opened": 0, "closed": 0, "errors": 0}
    _con(name).close()                               # exists from the first pass, so backups include it
    session = cal.session(now.astimezone(cal.ET).date())
    if not session or not session[0] <= now < session[1]:
        return out
    with closing(_con(name)) as c:
        for t in c.execute("SELECT * FROM trades WHERE closed_at IS NULL").fetchall():
            try:
                price = stock_price(t["symbol"])
                reason = "time" if now >= dt.datetime.fromisoformat(t["deadline"]) else (
                    hit(price, t["stock_stop"], t["stock_target"]) if price else None)
                if not reason:
                    continue
                q = fetch_quote(t["symbol"], t["expiry"], t["strike"], t["option_type"])
                if not q:
                    continue
                pnl = round((q["bid"] - t["entry_ask"]) * 100 - 2 * FEE, 2)
                with c:
                    c.execute("UPDATE trades SET closed_at=?, exit_bid=?, exit_ask=?, exit_reason=?, pnl=? "
                              "WHERE shadow_id=?", (now.isoformat(), q["bid"], q["ask"], reason, pnl, t["shadow_id"]))
                out["closed"] += 1
            except Exception:
                out["errors"] += 1
        for r in candidates(now.astimezone(cal.ET).date().isoformat()):
            try:
                age = (now - dt.datetime.fromisoformat(r["created_at"])).total_seconds()
                if not 0 <= age <= ENTRY_WINDOW_S or not (r["stock_stop"] and r["stock_target"]):
                    continue
                if c.execute("SELECT 1 FROM trades WHERE shadow_id=? OR (symbol=? AND closed_at IS NULL)",
                             (r["shadow_id"], r["symbol"])).fetchone():
                    continue
                end = deadline(now, r["expiry"])
                price = stock_price(r["symbol"])
                if now >= end or not price or hit(price, r["stock_stop"], r["stock_target"]):
                    continue
                q = fetch_quote(r["symbol"], r["expiry"], r["strike"], r["option_type"])
                if not q or q["bid"] <= 0 or q["ask"] * 100 > MAX_COST:
                    continue
                with c:
                    c.execute("INSERT INTO trades (shadow_id,symbol,expiry,strike,option_type,stock_stop,stock_target,"
                              "ev,opened_at,entry_bid,entry_ask,last_trade_at,deadline) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                              (r["shadow_id"], r["symbol"], r["expiry"], r["strike"], r["option_type"], r["stock_stop"],
                               r["stock_target"], r["ev_after_costs"], now.isoformat(), q["bid"], q["ask"],
                               q["last_trade_at"], end.isoformat()))
                out["opened"] += 1
            except Exception:
                out["errors"] += 1
    return out


def _stats(ts: List[sqlite3.Row]) -> Dict[str, Any]:
    done = [t for t in ts if t["closed_at"]]
    events: List[Tuple[dt.datetime, float]] = []
    for t in ts:
        cost = t["entry_ask"] * 100
        events.append((dt.datetime.fromisoformat(t["opened_at"]), cost))
        if t["closed_at"]:
            events.append((dt.datetime.fromisoformat(t["closed_at"]), -cost))
    held = peak = 0.0
    for _, amount in sorted(events):
        held += amount
        peak = max(peak, held)
    return {"closed": len(done), "still_open": len(ts) - len(done),
            "net_pnl": round(sum(t["pnl"] for t in done), 2),
            "win_rate": round(sum(t["pnl"] > 0 for t in done) / len(done), 2) if done else None,
            "worst_trade": min((t["pnl"] for t in done), default=None), "peak_premium_tied_up": round(peak, 2)}


def _by_week(name: str = "ch007_options.db") -> Dict[str, list]:
    with closing(_con(name)) as c:
        ts = c.execute("SELECT * FROM trades ORDER BY opened_at").fetchall()
    weeks: Dict[str, list] = {}
    for t in ts:
        y, w, _ = dt.datetime.fromisoformat(t["opened_at"]).astimezone(cal.ET).isocalendar()
        weeks.setdefault(f"{y}-W{w:02d}", []).append(t)
    return weeks


def report() -> Dict[str, Any]:
    """Per ISO week of entry."""
    weeks = _by_week()
    return {k: {**_stats(v), "ev_positive": _stats([t for t in v if (t["ev"] or 0) > 0]),
                "ev_not_positive": _stats([t for t in v if (t["ev"] or 0) <= 0])} for k, v in weeks.items()}


if __name__ == "__main__":
    import json
    print(json.dumps(report(), indent=1))
