"""CH-011 exit policies and CH-010 expiry buckets, replayed over bars and recorded quotes. Pure functions.

Conservative ordering: within one bar a stop is assumed before a target; a gap through a level fills at the open.
Nothing at or before the entry time is ever read.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
from typing import Any, Dict, List, Optional

from paper import ch007_options
from paper import market_calendar as cal
from paper.canonical_bridge import evaluate_contract_quality
from canonical.contract_quality import DEFAULT_POLICY      # path set up by canonical_bridge

from . import data, options_math
from .registry import DTE_BUCKETS, FEE_PER_CONTRACT_SIDE, MAX_COST

# name: target in R, trail in R behind the best high, sessions held (entry day = 0), half off at +1R
STOCK_POLICIES = {
    "current": {"target": "signal", "days": 10},
    "target_1R": {"target": 1.0, "days": 10},
    "trail_1R": {"trail": 1.0, "days": 10},
    "vol_trail_2ATR": {"trail": 2.0 / 1.5, "days": 10},        # the stop sits 1.5 ATR below entry
    "half_at_1R": {"target": "signal", "partial": 1.0, "days": 10},
    "time_3d": {"target": None, "days": 3},
    "time_5d": {"target": None, "days": 5},
    "close_invalidation": {"target": "signal", "on_close": True, "days": 10},
}


def stock_exit(entry: float, stop: float, target: float, t: dt.datetime, bars: List[Dict[str, Any]],
               policy: Dict[str, Any], slip_pct: float) -> Optional[Dict[str, Any]]:
    """Result in R (multiples of entry-stop). None = not finished, or no data."""
    risk = entry - stop
    if risk <= 0:
        return None
    paid = entry * (1 + slip_pct / 100)
    tgt = target if policy.get("target") == "signal" else (entry + policy["target"] * risk if policy.get("target") else None)
    level, best, days, part, ambiguous = stop, entry, [], None, False

    def done(px: float, why: str, at: dt.datetime) -> Dict[str, Any]:
        sold = px * (1 - slip_pct / 100)
        r = (sold - paid) / risk
        if part is not None:
            r = 0.5 * part + 0.5 * r
        return {"r": round(r, 4), "why": why, "at": at, "price": px, "ambiguous": ambiguous}

    for b in bars:
        if b["start"] < t:
            continue
        day = b["start"].astimezone(data.ET).date()
        if not days or days[-1] != day:
            expected = days[-1] + dt.timedelta(days=1) if days else t.astimezone(data.ET).date()
            while cal.session(expected) is None:
                expected += dt.timedelta(days=1)
            if day != expected:
                return None                                     # a missing session: unknown, never skipped over
            days.append(day)
        held = len(days) - 1
        session = cal.session(day)
        last_bar = bool(session) and b["end"] >= session[1] - dt.timedelta(minutes=15)
        if policy.get("on_close"):
            if last_bar and b["c"] <= level:
                return done(b["c"], "stop", b["end"])
        elif b["l"] <= level:
            ambiguous = ambiguous or (tgt is not None and b["h"] >= tgt)
            return done(min(level, b["o"]), "stop", b["end"])
        if tgt is not None and b["h"] >= tgt:
            return done(max(tgt, b["o"]), "target", b["end"])
        if policy.get("partial") and part is None and b["h"] >= entry + policy["partial"] * risk:
            part = (max(entry + policy["partial"] * risk, b["o"]) * (1 - slip_pct / 100) - paid) / risk
        if held >= policy["days"] and last_bar:
            return done(b["c"], "time", b["end"])
        if policy.get("trail"):                                 # moves only after the bar closes
            best = max(best, b["h"])
            level = max(level, best - policy["trail"] * risk)
    return None


OPTION_POLICIES = {
    "current": {"stock": True},
    "take_50_stop_50": {"up": 0.5, "down": 0.5},
    "trail_30": {"trail": 0.3},
    "next_day_close": {"days": 1},
    "stock_invalidation_only": {"stock_stop": True},
}
QUOTE_GRACE = dt.timedelta(minutes=45)
_POLICY = dataclasses.replace(DEFAULT_POLICY, min_dte_days=1)


def option_exit(watch: Dict[str, Any], expiry: str, quotes: List[Dict[str, Any]], policy: Dict[str, Any],
                fill: str = "natural") -> Dict[str, Any]:
    """Buy the first two-sided quote after the event, sell by `policy`, both from recorded quotes.
    status: closed | open | indeterminate (never a made-up fill)."""
    extra = 0.01 if fill == "pessimistic" else 0.0
    start = data.parse(watch["created_at"])
    usable = [(data.parse(q["ts"]), q) for q in quotes if data.parse(q["ts"]) >= start]
    first = next(((t, q) for t, q in usable if q["ask"] and q["bid"] and q["ask"] >= q["bid"] > 0), None)
    if first is None or first[0] - start > QUOTE_GRACE:
        return {"status": "indeterminate", "why": "no two-sided quote near entry"}
    t0, q0 = first
    paid = q0["ask"] + extra
    end = ch007_options.deadline(t0, expiry)
    if policy.get("days"):
        day = t0.astimezone(data.ET).date() + dt.timedelta(days=1)
        while cal.session(day) is None:
            day += dt.timedelta(days=1)
        end = min(cal.session(day)[1] - dt.timedelta(minutes=15), cal.session(dt.date.fromisoformat(expiry))[1]
                  if cal.session(dt.date.fromisoformat(expiry)) else end)
    best, pending = q0["bid"], None
    for t, q in usable:
        if t <= t0:
            continue
        bid, s = q["bid"], q["underlying"]
        why = pending
        if not why:
            call = q["side"] == "CALL"
            if (policy.get("stock") or policy.get("stock_stop")) and s:
                hit = ch007_options.hit(s, watch["stop"], watch["target"])
                why = hit if hit and (policy.get("stock") or hit == "stock_stop") else None
            if bid is not None:
                if "up" in policy and bid >= paid * (1 + policy["up"]):
                    why = "premium_target"
                if "down" in policy and bid <= paid * (1 - policy["down"]):
                    why = "premium_stop"
                best = max(best, bid)
                if "trail" in policy and bid <= best * (1 - policy["trail"]):
                    why = "trail"
            if not why and t >= end:
                why = "time"
        if not why:
            continue
        if bid is None or not (q["ask"] and q["ask"] > 0):      # wait for a usable quote; a zero bid is real
            pending = why
            if t > end + QUOTE_GRACE:
                break
            continue
        if why == "time" and t > end + QUOTE_GRACE:
            break
        sold = max(0.0, bid - extra)
        gross = (q["bid"] + q["ask"]) / 2 - (q0["bid"] + q0["ask"]) / 2
        return {"status": "closed", "why": why, "entry_at": t0, "exit_at": t, "entry_ask": paid, "exit_bid": sold,
                "net": round((sold - paid) * 100 - 2 * FEE_PER_CONTRACT_SIDE, 2), "gross": round(gross * 100, 2),
                "premium": round(paid * 100, 2)}
    last = usable[-1][0]
    if last > end + QUOTE_GRACE or pending:
        return {"status": "indeterminate", "why": "no usable quote at the exit"}
    return {"status": "open"}


def bucket_name(dte: int) -> Optional[str]:
    return next((f"{a}-{b}" for a, b in DTE_BUCKETS if a <= dte <= b), None)


def describe(watch: Dict[str, Any], c: Dict[str, Any], q: Dict[str, Any]) -> Dict[str, Any]:
    """Entry-time attributes of one contract. Delta is modelled from the quoted IV."""
    mid = (q["bid"] + q["ask"]) / 2 if q.get("bid") and q.get("ask") else None
    t = (dt.date.fromisoformat(c["expiry"]) - data.parse(watch["created_at"]).astimezone(data.ET).date()).days
    s = q.get("underlying") or watch["underlying"]
    iv = options_math.implied_vol(mid, s, c["strike"], t / 365, c["side"] == "CALL") if mid else None
    g = options_math.greeks(s, c["strike"], t / 365, iv, c["side"] == "CALL") if iv else None
    return {"dte": t, "moneyness_pct": round((c["strike"] / s - 1) * 100, 2), "delta": round(g["delta"], 3) if g else None,
            "iv": iv, "spread_pct": round((q["ask"] - q["bid"]) / mid * 100, 1) if mid else None,
            "open_interest": q.get("open_interest"), "volume": q.get("volume"),
            "premium": round(q["ask"] * 100, 2) if q.get("ask") else None}


def eligible(watch: Dict[str, Any], c: Dict[str, Any], q: Dict[str, Any]) -> bool:
    """The canonical contract check on entry-time facts, plus cost <= MAX_COST. The only change from the paper
    rules: expiries under 7 days are allowed here so the 1-7 bucket can be studied (shadow only)."""
    if not q.get("ask") or q["ask"] * 100 > MAX_COST:
        return False
    day = data.parse(watch["created_at"]).astimezone(data.ET).date()
    return evaluate_contract_quality(
        strike=c["strike"], underlying=q.get("underlying") or watch["underlying"], side=c["side"], bid=q.get("bid"),
        ask=q.get("ask"), volume=q.get("volume"), open_interest=q.get("open_interest"),
        implied_volatility=q.get("iv"), delta=None, dte=(dt.date.fromisoformat(c["expiry"]) - day).days,
        quote_timestamp=q.get("quote_time"), session_open=True, now=data.parse(q["ts"]),
        policy=_POLICY).quality_pass
