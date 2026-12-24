"""CH-007/008 trade economics, CH-010 expiry buckets, CH-011 exits, CH-012 pricing."""
from __future__ import annotations

import datetime as dt
from statistics import median, pstdev
from typing import Any, Dict, List, Optional

from . import data, options_math, replay, signals, stats
from .registry import DTE_BUCKETS, FORWARD_START, STOCK_SLIPPAGE_PCT


def _brief(pairs, alpha=0.05) -> Dict[str, Any]:
    return stats.summary(pairs, alpha)


def _spot(symbol: str, at: dt.datetime, cache: Dict[str, list]) -> Optional[float]:
    """Close of the last 5-minute bar finished by `at` (within 20 minutes)."""
    if symbol not in cache:
        cache[symbol] = data.intraday(symbol)
    done = [b for b in cache[symbol] if dt.timedelta(0) <= at - b["end"] <= dt.timedelta(minutes=20)]
    return done[-1]["c"] if done else None


def attribution(t: Dict[str, Any], s0: Optional[float], s1: Optional[float]) -> Optional[Dict[str, float]]:
    """Dollar split of one closed contract, modelled from the mid-price implied volatility at both ends."""
    if not (s0 and s1 and t["closed_at"]):
        return None
    a, b = data.parse(t["opened_at"]), data.parse(t["closed_at"])
    call = str(t["option_type"]).upper().startswith("C")
    expiry = dt.datetime.combine(dt.date.fromisoformat(t["expiry"]), dt.time(16), data.ET)
    t0, t1 = ((expiry - x).total_seconds() / 31_536_000 for x in (a, b))
    m0, m1 = (t["entry_bid"] + t["entry_ask"]) / 2, (t["exit_bid"] + t["exit_ask"]) / 2
    iv0 = options_math.implied_vol(m0, s0, t["strike"], t0, call)
    iv1 = options_math.implied_vol(m1, s1, t["strike"], t1, call)
    g = options_math.greeks(s0, t["strike"], t0, iv0, call) if iv0 else None
    if not g or not iv1:
        return None
    ds, days = s1 - s0, (b - a).total_seconds() / 86400
    direction = (g["delta"] * ds + 0.5 * g["gamma"] * ds * ds) * 100
    decay, vega = g["theta"] * days * 100, g["vega"] * (iv1 - iv0) * 100
    spread = -((t["entry_ask"] - m0) + (m1 - t["exit_bid"])) * 100
    return {"direction": round(direction, 2), "time_decay": round(decay, 2), "volatility": round(vega, 2),
            "spread": round(spread, 2), "fees": -0.1,
            "unexplained": round((m1 - m0) * 100 - direction - decay - vega, 2)}


def trade_tests() -> Dict[str, Any]:
    out, cache = {}, {}
    for eid, name in (("CH-007", "ch007_options.db"), ("CH-008", "ch008_options.db")):
        trades = data.rows(("shadow", name), "SELECT * FROM trades ORDER BY opened_at")
        done = [t for t in trades if t["closed_at"]]
        net = [(t["opened_at"], t["pnl"]) for t in done]
        gross = [((t["exit_bid"] + t["exit_ask"]) - (t["entry_bid"] + t["entry_ask"])) * 50 for t in done]
        premium = sum(t["entry_ask"] * 100 for t in done)
        parts = [a for t in done if (a := attribution(t, _spot(t["symbol"], data.parse(t["opened_at"]), cache),
                                                       _spot(t["symbol"], data.parse(t["closed_at"]), cache)))]
        fwd = [p for p in net if p[0] >= FORWARD_START]
        out[eid] = {"closed": len(done), "open": len(trades) - len(done), "net": _brief(net),
                    "gross_at_mid": round(sum(gross), 2), "costs": round(sum(gross) - sum(p[1] for p in net), 2),
                    "premium_paid": round(premium, 2),
                    "return_on_premium": round(sum(p[1] for p in net) / premium, 3) if premium else None,
                    "attribution": {k: round(sum(a[k] for a in parts), 2) for k in parts[0]} if parts else None,
                    "attributed_trades": len(parts),
                    "gate": stats.gate_status(fwd, trading_days=len({p[0][:10] for p in fwd})),
                    "trades": [{k: t[k] for k in ("symbol", "expiry", "strike", "option_type", "opened_at",
                                                  "entry_ask", "closed_at", "exit_bid", "exit_reason", "pnl")}
                               for t in trades]}
    return out


def _watches():
    watches = data.rows(("research", "research.db"), "SELECT * FROM watches ORDER BY created_at")
    for w in watches:
        contracts = data.rows(("research", "research.db"), "SELECT expiry,strike,side,bucket FROM watch_contracts "
                              "WHERE watch_id=?", (w["watch_id"],))
        for c in contracts:
            c["quotes"] = data.rows(("research", "research.db"), "SELECT * FROM option_quotes WHERE symbol=? AND "
                                    "expiry=? AND strike=? AND side=? AND ts>=? AND ts<=? ORDER BY ts",
                                    (w["symbol"], c["expiry"], c["strike"], c["side"], w["created_at"], w["until"]))
            first = next((q for q in c["quotes"] if q["bid"] and q["ask"]), None)
            c["eligible"] = bool(first) and replay.eligible(w, c, first)
            c["attrs"] = replay.describe(w, c, first) if first else None
        yield w, contracts


def _nearest(contracts: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    ok = [c for c in contracts if c["eligible"]]
    return min(ok, key=lambda c: (c["expiry"], c["strike"] if c["side"] == "CALL" else -c["strike"])) if ok else None


def recorded() -> Dict[str, Any]:
    """CH-010 and option CH-011 from the recorder's quotes, plus every contract individually (retrospective)."""
    buckets = {f"{a}-{b}": {"events": 0, "eligible": 0, "natural": [], "pess": [], "regime": [], "indeterminate": 0,
                            "open": 0, "premium": []} for a, b in DTE_BUCKETS}
    policies: Dict[str, Dict[str, list]] = {p: {"net": [], "diff": []} for p in replay.OPTION_POLICIES}
    contracts_seen = []
    n_watch = 0
    for w, contracts in _watches():
        n_watch += 1
        for c in contracts:
            res = replay.option_exit(w, c["expiry"], c["quotes"], replay.OPTION_POLICIES["current"])
            contracts_seen.append({"symbol": w["symbol"], "day": w["session_date"], "expiry": c["expiry"],
                                   "strike": c["strike"], "side": c["side"], "eligible_at_entry": c["eligible"],
                                   **(c["attrs"] or {}), "status": res["status"], "net": res.get("net")})
        for name, b in buckets.items():
            group = [c for c in contracts if c["bucket"] == name]
            if not group:
                continue
            b["events"] += 1
            pick = _nearest(group)
            if not pick:
                continue
            b["eligible"] += 1
            res = replay.option_exit(w, pick["expiry"], pick["quotes"], replay.OPTION_POLICIES["current"])
            if res["status"] != "closed":
                b["indeterminate" if res["status"] == "indeterminate" else "open"] += 1
                continue
            bad = replay.option_exit(w, pick["expiry"], pick["quotes"], replay.OPTION_POLICIES["current"], "pessimistic")
            b["natural"].append((w["session_date"], res["net"]))
            b["regime"].append((w["regime"], res["net"]))
            b["premium"].append(res["premium"])
            if bad["status"] == "closed":
                b["pess"].append(bad["net"])
        pick = _nearest([c for c in contracts if (c["attrs"] or {}).get("dte", 0) >= 7])
        if pick:
            res = {p: replay.option_exit(w, pick["expiry"], pick["quotes"], cfg)
                   for p, cfg in replay.OPTION_POLICIES.items()}
            if all(r["status"] == "closed" for r in res.values()):          # paired: identical events for all
                for p, r in res.items():
                    policies[p]["net"].append((w["session_date"], r["net"]))
                    policies[p]["diff"].append((w["session_date"], r["net"] - res["current"]["net"]))
    q = (data.rows(("research", "research.db"), "SELECT COUNT(*) n, SUM(bid>0 AND ask>0) two FROM option_quotes")
         or [{"n": 0, "two": 0}])[0]
    two_sided = bool(q["n"]) and q["two"] / q["n"] >= 0.9                       # gate A, as registered
    ch010 = {}
    for name, b in buckets.items():
        pess = sum(b["pess"]) / len(b["pess"]) if b["pess"] else None
        ch010[name] = {"events": b["events"], "with_eligible_contract": b["eligible"],
                       "indeterminate": b["indeterminate"], "open": b["open"], "net": _brief(b["natural"]),
                       "pessimistic_mean": round(pess, 2) if pess is not None else None,
                       "median_premium": median(b["premium"]) if b["premium"] else None,
                       "gate": stats.gate_status(b["natural"], variants=len(DTE_BUCKETS), pessimistic_mean=pess,
                                                 regimes=b["regime"], integrity=two_sided)}
    ch011 = {p: {"net": _brief(v["net"]), "minus_current": _brief(v["diff"], 0.05 / (len(policies) - 1))}
             for p, v in policies.items()}
    return {"watched_events": n_watch, "ch010": ch010, "ch011_options": ch011, "contracts": contracts_seen,
            "contracts_note": "every recorded contract individually, in hindsight. Not strategy performance."}


def stock_exits(evs: List[Dict[str, Any]], today: str) -> Dict[str, Any]:
    """Identical TRADEABLE entries under every stock policy. Only events old enough for all to have finished."""
    spy_days = [b["day"] for b in data.daily("SPY", today)]
    cache: Dict[str, list] = {}
    results = {s: {p: [] for p in replay.STOCK_POLICIES} for s in STOCK_SLIPPAGE_PCT}
    diffs = {p: [] for p in replay.STOCK_POLICIES}
    used = dropped = ambiguous = 0
    for e in evs:
        if e["action"] != "TRADEABLE" or len([d for d in spy_days if d > e["session_date"]]) < 11:
            continue
        sym = e["symbol"]
        if sym not in cache:
            cache[sym] = data.intraday(sym)
        t, ref = data.parse(e["created_at"]), e.get("ref")
        if not ref or not e["stop"] < ref < e["target"]:           # no price, or already through a level
            dropped += 1
            continue
        res = {s: {p: replay.stock_exit(ref, e["stop"], e["target"], t, cache[sym], cfg, s)
                   for p, cfg in replay.STOCK_POLICIES.items()} for s in STOCK_SLIPPAGE_PCT}
        if not all(r for by in res.values() for r in by.values()):
            dropped += 1
            continue
        used += 1
        ambiguous += any(r["ambiguous"] for r in res[0.05].values())
        for s in STOCK_SLIPPAGE_PCT:
            for p, r in res[s].items():
                results[s][p].append((e["session_date"], r["r"]))
        for p, r in res[0.05].items():
            diffs[p].append((e["session_date"], r["r"] - res[0.05]["current"]["r"]))
    k = len(replay.STOCK_POLICIES) - 1
    forward = {p: [x for x in v if x[0] >= FORWARD_START] for p, v in diffs.items() if p != "current"}
    best = max(forward, key=lambda p: sum(x for _, x in forward[p]))
    return {"events": used, "dropped_for_missing_bars": dropped, "ambiguous_bars": ambiguous, "unit": "R",
            "best_forward": best, "gate": stats.gate_status(forward[best], variants=k),
            "policies": {p: {"net": _brief(results[0.05][p]), "minus_current": _brief(diffs[p], 0.05 / k),
                             "mean_by_slippage": {str(s): _brief(results[s][p]).get("mean") for s in STOCK_SLIPPAGE_PCT}}
                         for p in replay.STOCK_POLICIES}}


def realized_vol(symbol: str, day: str) -> Optional[float]:
    closes = [b["c"] for b in data.daily(symbol) if b["day"] < day][-21:]
    rets = [b / a - 1 for a, b in zip(closes, closes[1:])]
    return pstdev(rets) * 252 ** 0.5 if len(rets) >= 20 else None


def pricing() -> Dict[str, Any]:
    """CH-012. One row per contract per day; only two-sided quotes (provider IV without a quote is junk)."""
    seen, out = set(), []
    for r in data.ledger("SELECT session_date,symbol,expiry,strike,option_type,bid,ask,underlying_price,"
                         "quality_eligible FROM options_shadow WHERE bid>0 AND ask>=bid AND underlying_price>0 "
                         "ORDER BY created_at"):
        key = (r["session_date"], r["symbol"], r["expiry"], r["strike"])
        if key in seen:
            continue
        seen.add(key)
        dte = (dt.date.fromisoformat(r["expiry"]) - dt.date.fromisoformat(r["session_date"])).days
        mid, call = (r["bid"] + r["ask"]) / 2, str(r["option_type"]).upper().startswith("C")
        iv = options_math.implied_vol(mid, r["underlying_price"], r["strike"], dte / 365, call) if dte > 0 else None
        rv = realized_vol(r["symbol"], r["session_date"])
        if not iv or not rv:
            continue
        breakeven = (r["strike"] + (r["ask"] if call else -r["ask"])) / r["underlying_price"] - 1
        out.append({"dte": dte, "iv": iv, "rv": rv, "spread_pct": (r["ask"] - r["bid"]) / mid * 100,
                    "breakeven_move_pct": abs(breakeven) * 100,
                    "one_sigma_move_pct": rv * (min(dte, 7) / 365) ** 0.5 * 100})

    def block(rows):
        if not rows:
            return {"n": 0}
        m = lambda f: round(median(f(x) for x in rows), 3)
        return {"n": len(rows), "median_iv": m(lambda x: x["iv"]), "median_realized_vol": m(lambda x: x["rv"]),
                "median_iv_minus_rv": m(lambda x: x["iv"] - x["rv"]),
                "share_iv_above_rv": round(sum(x["iv"] > x["rv"] for x in rows) / len(rows), 3),
                "median_spread_pct_of_premium": m(lambda x: x["spread_pct"]),
                "median_breakeven_move_pct": m(lambda x: x["breakeven_move_pct"]),
                "median_one_week_sigma_pct": m(lambda x: x["one_sigma_move_pct"])}

    return {"all": block(out),
            "by_dte": {f"{a}-{b}": block([x for x in out if a <= x["dte"] <= b]) for a, b in DTE_BUCKETS},
            "limits": "IV solved from the recorded mid with a European no-dividend model; realized volatility is the "
                      "20 sessions before the quote. No IV history, so no IV rank or percentile; earnings dates "
                      "are not stored, so event effects are not separated."}
