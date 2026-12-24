"""Metrics with week-clustered bootstrap. Trades in the same week are correlated, so whole weeks are resampled."""
from __future__ import annotations

import datetime as dt
import math
import random
from statistics import mean, median, pstdev, stdev
from typing import Any, Dict, List, Optional, Sequence, Tuple


def week_of(day: str) -> str:
    y, w, _ = dt.date.fromisoformat(day[:10]).isocalendar()
    return f"{y}-W{w:02d}"


def bootstrap(values: Sequence[Tuple[str, float]], alpha: float = 0.05, n: int = 4000) -> Optional[List[float]]:
    """Interval for the mean from (day, value) pairs. None under 3 distinct weeks: that is not an interval."""
    weeks: Dict[str, List[float]] = {}
    for day, v in values:
        weeks.setdefault(week_of(day), []).append(v)
    if len(weeks) < 3:
        return None
    blocks, rng, means = list(weeks.values()), random.Random(7), []
    for _ in range(n):
        pick = [x for _ in blocks for x in rng.choice(blocks)]
        means.append(sum(pick) / len(pick))
    means.sort()
    return [round(means[int(n * alpha / 2)], 4), round(means[min(n - 1, int(n * (1 - alpha / 2)))], 4)]


def needed_n(values: Sequence[float]) -> Optional[int]:
    """Observations for 80% power (two-sided 5%) to tell the observed mean from zero, ignoring clustering
    (so it is a floor, not a promise)."""
    if len(values) < 10:
        return None
    m, s = mean(values), stdev(values)
    return None if not m else int(math.ceil(((1.96 + 0.84) * s / abs(m)) ** 2))


def summary(pairs: Sequence[Tuple[str, float]], alpha: float = 0.05) -> Dict[str, Any]:
    """pairs = (entry day, net result)."""
    pairs = sorted(pairs, key=lambda p: p[0])
    v = [x for _, x in pairs]
    if not v:
        return {"n": 0}
    wins, losses = [x for x in v if x > 0], [x for x in v if x <= 0]
    total = peak = dd = 0.0
    curve = []
    for day, x in pairs:
        total += x
        peak = max(peak, total)
        dd = max(dd, peak - total)
        curve.append([day[:10], round(total, 4)])
    out = {"n": len(v), "weeks": len({week_of(d) for d, _ in pairs}), "total": round(total, 4),
           "mean": round(mean(v), 4), "median": round(median(v), 4), "win_rate": round(len(wins) / len(v), 3),
           "avg_win": round(mean(wins), 4) if wins else None, "avg_loss": round(mean(losses), 4) if losses else None,
           "profit_factor": round(sum(wins) / -sum(losses), 3) if sum(losses) < 0 else None,
           "max_drawdown": round(dd, 4), "worst": round(min(v), 4), "best": round(max(v), 4),
           "ci95": bootstrap(pairs, alpha), "needed_n": needed_n(v), "curve": curve}
    if len(v) >= 30 and pstdev(v):
        down = math.sqrt(sum(min(x, 0) ** 2 for x in v) / len(v))
        out["sharpe_per_trade"] = round(mean(v) / stdev(v), 3)
        out["sortino_per_trade"] = round(mean(v) / down, 3) if down else None
    return out


def gate_status(forward: Sequence[Tuple[str, float]], variants: int = 1, pessimistic_mean: Optional[float] = None,
                regimes: Sequence[Tuple[str, float]] = (), trading_days: int = 0, integrity: bool = True) -> Dict[str, Any]:
    """Gates on FORWARD observations only. `regimes` = (regime, value)."""
    from .registry import MIN_FORWARD_DAYS, MIN_FORWARD_N, MIN_FORWARD_WEEKS
    s = summary(forward, alpha=0.05 / max(variants, 1))
    n, ci = s.get("n", 0), s.get("ci95")
    by: Dict[str, List[float]] = {}
    for k, v in regimes:
        by.setdefault(k, []).append(v)
    g = {"A": bool(integrity) and n > 0}          # nothing to certify without observations
    g["B"] = g["A"] and n > 0 and s["mean"] > 0
    g["C"] = g["B"] and n >= max(MIN_FORWARD_N, s.get("needed_n") or 0) and s["weeks"] >= MIN_FORWARD_WEEKS
    g["D"] = g["C"] and bool(ci) and ci[0] > 0
    good = [k for k, v in by.items() if len(v) >= 20 and mean(v) > 0]
    g["E"] = g["D"] and (pessimistic_mean or 0) > 0 and len(good) >= 2
    g["F"] = g["E"] and trading_days >= MIN_FORWARD_DAYS
    if g["D"]:
        status = "Under independent validation"
    elif n >= 30 and ci and ci[1] < 0:
        status = "Failing"
    elif g["C"]:
        status = "Promising"
    elif n < 30:
        status = "Collecting data"
    else:
        status = "Inconclusive"
    return {"gates": g, "status": status, "forward_n": n}
