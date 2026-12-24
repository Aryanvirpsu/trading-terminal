"""Forward option-quote recorder: the shared market snapshots CH-010 and CH-011 replay.

For a new TRADEABLE/MONITOR event it fixes a set of contracts (one expiry per days-to-expiry bucket, a few strikes
near the money) using only what exists then, and records their quotes every 15 minutes for 5 sessions.
Writes only research.db. Bounded: at most MAX_ACTIVE events, so at most ~4 requests per event per pass.
"""
from __future__ import annotations

import datetime as dt
import math
import time
from contextlib import closing
from typing import Any, Dict, List, Optional

from paper import market_calendar as cal

from . import data
from .registry import DTE_BUCKETS, FORWARD_START

MAX_ACTIVE = 20
EVERY_MIN = 15
NEW_WINDOW_S = 900
SESSIONS = 5
MAX_STRIKES = 6
ERROR_BREAKER = 5


def _num(x: Any) -> Optional[float]:
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


class Provider:
    """Yahoo through yfinance. A test replaces this."""

    def expiries(self, symbol: str) -> List[str]:
        import yfinance as yf
        return list(yf.Ticker(symbol).options)

    def chain(self, symbol: str, expiry: str) -> Dict[str, Any]:
        import yfinance as yf
        c = yf.Ticker(symbol).option_chain(expiry)
        u = c.underlying or {}
        stamp = u.get("regularMarketTime")
        rows = []
        for side, df in (("CALL", c.calls), ("PUT", c.puts)):
            for r in df.to_dict("records"):
                rows.append({"side": side, "strike": _num(r.get("strike")), "bid": _num(r.get("bid")),
                             "ask": _num(r.get("ask")), "last": _num(r.get("lastPrice")),
                             "volume": _num(r.get("volume")) or 0, "open_interest": _num(r.get("openInterest")) or 0,
                             "iv": _num(r.get("impliedVolatility"))})
        return {"underlying": _num(u.get("regularMarketPrice")), "rows": rows,
                "quote_time": dt.datetime.fromtimestamp(stamp, dt.timezone.utc).isoformat() if stamp else None}


def pick_expiries(expiries: List[str], today: dt.date) -> List[tuple]:
    out = []
    for low, high in DTE_BUCKETS:
        hit = next((e for e in sorted(expiries) if low <= (dt.date.fromisoformat(e) - today).days <= high), None)
        if hit:
            out.append((f"{low}-{high}", hit))
    return out


def pick_strikes(rows: List[Dict[str, Any]], side: str, underlying: float) -> List[float]:
    """One strike in the money, the rest out to 7%."""
    sign = 1 if side == "CALL" else -1
    ordered = sorted({r["strike"] for r in rows if r["side"] == side and r["strike"]}, reverse=sign < 0)
    inside = [k for k in ordered if sign * (k - underlying) < 0][-1:]
    outside = [k for k in ordered if 0 <= sign * (k - underlying) <= underlying * 0.07]
    return (inside + outside)[:MAX_STRIKES]


def until(created: dt.datetime) -> dt.datetime:
    day, n = created.astimezone(data.ET).date(), 0
    while n < SESSIONS:
        day += dt.timedelta(days=1)
        n += cal.session(day) is not None
    return cal.session(day)[1]


def _new_events(c, now: dt.datetime) -> List[Dict[str, Any]]:
    today = now.astimezone(data.ET).date().isoformat()
    if today < FORWARD_START:
        return []
    active = {r["symbol"] for r in c.execute("SELECT symbol FROM watches WHERE until>?", (now.isoformat(),))}
    out = []
    for r in data.ledger("SELECT signal_id,created_at,session_date,symbol,action,market_regime,entry,stop,target "
                         "FROM signals WHERE session_date=? AND action IN ('TRADEABLE','MONITOR') AND entry>0 "
                         "ORDER BY (action='TRADEABLE') DESC, created_at", (today,)):
        fresh = 0 <= (now - data.parse(r["created_at"])).total_seconds() <= NEW_WINDOW_S
        if fresh and r["symbol"] not in active and len(active) < MAX_ACTIVE and r["stop"] and r["target"]:
            active.add(r["symbol"])
            out.append(r)
    return out


def step(now: Optional[dt.datetime] = None, provider: Optional[Provider] = None,
         pause: float = 0.4) -> Dict[str, int]:
    now = now or dt.datetime.now(dt.timezone.utc)
    out = {"watched": 0, "requested": 0, "returned": 0, "two_sided": 0, "errors": 0}
    session = cal.session(now.astimezone(data.ET).date())
    if not session or not session[0] + dt.timedelta(minutes=10) <= now < session[1]:
        return out                      # quotes right after the open are mostly empty
    provider = provider or Provider()
    started = time.monotonic()
    with closing(data.research_db()) as c:
        last = c.execute("SELECT MAX(ts) FROM recorder_log").fetchone()[0]
        new = _new_events(c, now)
        if not new and last and (now - data.parse(last)).total_seconds() < EVERY_MIN * 60 - 30:
            return out
        chains: Dict[tuple, Any] = {}

        def chain(symbol: str, expiry: str):
            key = (symbol, expiry)
            if key not in chains:
                if out["errors"] >= ERROR_BREAKER:
                    return None
                out["requested"] += 1
                time.sleep(pause)
                try:
                    chains[key] = provider.chain(symbol, expiry)
                    out["returned"] += 1
                except Exception:
                    out["errors"] += 1
                    chains[key] = None
            return chains[key]

        for e in new:
            try:
                picked = pick_expiries(provider.expiries(e["symbol"]), now.astimezone(data.ET).date())
            except Exception:
                out["errors"] += 1
                continue
            side = "CALL" if e["target"] >= e["stop"] else "PUT"
            contracts = []
            for name, expiry in picked:
                got = chain(e["symbol"], expiry)
                if got and got["underlying"]:
                    contracts += [(e["signal_id"], expiry, k, side, name)
                                  for k in pick_strikes(got["rows"], side, got["underlying"])]
            if contracts:
                with c:
                    c.execute("INSERT OR IGNORE INTO watches VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                              (e["signal_id"], now.isoformat(), e["session_date"], e["symbol"], e["action"],
                               e["market_regime"], e["entry"], e["stop"], e["target"], side, until(now).isoformat()))
                    c.executemany("INSERT OR IGNORE INTO watch_contracts VALUES (?,?,?,?,?)", contracts)
                out["watched"] += 1
        wanted: Dict[tuple, set] = {}
        for r in c.execute("SELECT w.symbol,k.expiry,k.strike,k.side FROM watch_contracts k JOIN watches w USING "
                           "(watch_id) WHERE w.until>=? AND k.expiry>=?",
                           (now.isoformat(), now.astimezone(data.ET).date().isoformat())):
            wanted.setdefault((r["symbol"], r["expiry"]), set()).add((r["strike"], r["side"]))
        for (symbol, expiry), keys in wanted.items():
            got = chain(symbol, expiry)
            if not got:
                continue
            found = [r for r in got["rows"] if (r["strike"], r["side"]) in keys]
            out["two_sided"] += sum(1 for r in found if r["bid"] and r["ask"])
            with c:
                c.executemany("INSERT INTO option_quotes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                              [(now.isoformat(), symbol, expiry, r["strike"], r["side"], r["bid"], r["ask"], r["last"],
                                r["volume"], r["open_interest"], r["iv"], got["underlying"], got["quote_time"])
                               for r in found])
        with c:
            c.execute("INSERT INTO recorder_log VALUES (?,?,?,?,?,?)",
                      (now.isoformat(), out["requested"], out["returned"], out["two_sided"], out["errors"],
                       round(time.monotonic() - started, 1)))
    return out
