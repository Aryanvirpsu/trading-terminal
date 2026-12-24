"""CH-009: does the engine predict direction, independent of options?

One event per (symbol, day, action): the first one. Entry = the open of the first 5-minute bar starting after the
signal. NOT the ledger's `entry`: the journal stores the bottom of the entry range (price x 0.997) there, which is
not a price anyone could get. 1h uses the first completed
5-minute bar at least 60 minutes later; Nd uses the Nth later session's close. Excess returns are close-to-close
from the signal day, stock minus benchmark, so both legs share the same reference time.
"""
from __future__ import annotations

import datetime as dt
from statistics import median, pstdev
from typing import Any, Dict, List, Optional

from . import data, stats
from .registry import FORWARD_START

SECTOR_ETF = {"technology": "XLK", "communication": "XLC", "consumer_discretionary": "XLY", "consumer_staples": "XLP",
              "financials": "XLF", "health_care": "XLV", "industrials": "XLI", "energy": "XLE", "materials": "XLB",
              "utilities": "XLU", "real_estate": "XLRE"}
DAYS = {"1d": 1, "3d": 3, "5d": 5, "10d": 10}


def events() -> List[Dict[str, Any]]:
    seen, out = set(), []
    for r in data.ledger("SELECT session_date,created_at,symbol,action,sector,market_regime,quality,confidence,"
                         "entry,stop,target,strategy FROM signals WHERE entry>0 ORDER BY created_at"):
        key = (r["symbol"], r["session_date"], r["action"])
        if key not in seen:
            seen.add(key)
            out.append(r)
    return out


def vol_state(spy: List[Dict[str, Any]], day: str) -> Optional[str]:
    """SPY 20-day realized volatility before `day` against its own trailing 60 readings. Past data only."""
    closes = [b["c"] for b in spy if b["day"] < day]
    rets = [b / a - 1 for a, b in zip(closes, closes[1:])]
    vols = [pstdev(rets[i - 20:i]) for i in range(20, len(rets) + 1)]
    if len(vols) < 20:
        return None
    return "high volatility" if vols[-1] > median(vols[-60:]) else "low volatility"


def outcome(e: Dict[str, Any], bars: List[Dict[str, Any]], five: List[Dict[str, Any]],
            bench: Dict[str, List[Dict[str, Any]]]) -> Dict[str, Any]:
    t, day = data.parse(e["created_at"]), e["session_date"]
    later = [b for b in five if b["start"] >= t and b["start"].astimezone(data.ET).date().isoformat() == day]
    ref = later[0]["o"] if later and later[0]["start"] - t <= dt.timedelta(minutes=10) else None
    out: Dict[str, Any] = {"ref": ref}
    if ref is None:
        return out
    hour = next((b for b in later if b["end"] >= t + dt.timedelta(minutes=60)), None)
    out["1h"] = hour["c"] / ref - 1 if hour else None
    after = [b for b in bars if b["day"] > day]
    base = next((b for b in bars if b["day"] == day), None)
    for name, n in DAYS.items():
        done = len(after) >= n
        out[name] = after[n - 1]["c"] / ref - 1 if done else None
        for label, series in bench.items():
            later_b = [b for b in series if b["day"] > day]
            base_b = next((b for b in series if b["day"] == day), None)
            ok = done and base and base_b and len(later_b) >= n and later_b[n - 1]["day"] == after[n - 1]["day"]
            out[f"{name}_vs_{label}"] = (after[n - 1]["c"] / base["c"]) - (later_b[n - 1]["c"] / base_b["c"]) if ok else None
    window = later + after[:10]
    if len(after) >= 10:
        out["mfe"] = max(b["h"] for b in window) / ref - 1
        out["mae"] = min(b["l"] for b in window) / ref - 1
    return out


def bucket(q: Optional[float]) -> str:
    return "unknown" if q is None else "<30" if q < 30 else "30-45" if q < 45 else "45-60" if q < 60 else "60+"


def evaluated(evs: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    evs = events() if evs is None else evs
    spy = data.daily("SPY")
    cache: Dict[str, Any] = {}
    out = []
    for e in evs:
        s = e["symbol"]
        if s not in cache:
            cache[s] = (data.daily(s), data.intraday(s))
        etf = SECTOR_ETF.get(e["sector"])
        bench = {"spy": spy, **({"sector": data.daily(etf)} if etf else {})}
        out.append({**e, "vol": vol_state(spy, e["session_date"]), **outcome(e, *cache[s], bench)})
    return out


def _block(rows: List[Dict[str, Any]], field: str) -> Dict[str, Any]:
    pairs = [(r["session_date"], r[field] * 100) for r in rows if r.get(field) is not None]
    s = stats.summary(pairs)
    s.pop("curve", None)
    return s


def analyse(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Percent returns. `hit rate` is win_rate: share above zero."""
    fields = ["1h"] + [f"{h}{x}" for h in DAYS for x in ("", "_vs_spy", "_vs_sector")]
    by_action = {a: {f: _block([r for r in rows if r["action"] == a], f) for f in fields}
                 for a in ("TRADEABLE", "MONITOR", "REJECT")}
    trade = [r for r in rows if r["action"] == "TRADEABLE"]
    split = lambda key: {k: _block([r for r in trade if key(r) == k], "5d_vs_spy")
                         for k in sorted({str(key(r)) for r in trade})}
    excursions = [r for r in trade if r.get("mfe") is not None]
    forward = [(r["session_date"], r["5d_vs_spy"] * 100) for r in trade
               if r.get("5d_vs_spy") is not None and r["session_date"] >= FORWARD_START]
    return {"events": len(rows), "by_action": by_action,
            "by_quality": {k: _block([r for r in rows if bucket(r["quality"]) == k], "5d_vs_spy")
                           for k in ("<30", "30-45", "45-60", "60+")},
            "by_regime": split(lambda r: r["market_regime"]), "by_volatility": split(lambda r: r["vol"]),
            "by_strategy": split(lambda r: r["strategy"]),
            "median_mfe_pct": round(median(r["mfe"] for r in excursions) * 100, 2) if excursions else None,
            "median_mae_pct": round(median(r["mae"] for r in excursions) * 100, 2) if excursions else None,
            "gate": stats.gate_status(forward, variants=1,
                                      regimes=[(r["market_regime"], r["5d_vs_spy"] * 100) for r in trade
                                               if r.get("5d_vs_spy") is not None and r["session_date"] >= FORWARD_START],
                                      pessimistic_mean=(sum(v for _, v in forward) / len(forward) - 0.1) if forward else None)}
