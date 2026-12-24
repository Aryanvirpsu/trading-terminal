"""Black-Scholes, only for estimates that are labelled as modelled (no dividends, European)."""
from __future__ import annotations

import math
from typing import Dict, Optional

R = 0.042


def _cdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def price(s: float, k: float, t: float, iv: float, call: bool = True) -> float:
    if t <= 0 or iv <= 0:
        return max(0.0, (s - k) if call else (k - s))
    d1 = (math.log(s / k) + (R + iv * iv / 2) * t) / (iv * math.sqrt(t))
    d2 = d1 - iv * math.sqrt(t)
    if call:
        return s * _cdf(d1) - k * math.exp(-R * t) * _cdf(d2)
    return k * math.exp(-R * t) * _cdf(-d2) - s * _cdf(-d1)


def implied_vol(p: float, s: float, k: float, t: float, call: bool = True) -> Optional[float]:
    lo, hi = 0.01, 5.0
    if t <= 0 or p <= 0 or not price(s, k, t, lo, call) <= p <= price(s, k, t, hi, call):
        return None
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if price(s, k, t, mid, call) < p else (lo, mid)
    return round((lo + hi) / 2, 4)


def greeks(s: float, k: float, t: float, iv: float, call: bool = True) -> Optional[Dict[str, float]]:
    """delta, gamma, theta per calendar day, vega per 1.00 of volatility."""
    if t <= 0 or iv <= 0:
        return None
    sq = math.sqrt(t)
    d1 = (math.log(s / k) + (R + iv * iv / 2) * t) / (iv * sq)
    pdf = math.exp(-d1 * d1 / 2) / math.sqrt(2 * math.pi)
    d2 = d1 - iv * sq
    carry = R * k * math.exp(-R * t) * (_cdf(d2) if call else -_cdf(-d2))
    return {"delta": _cdf(d1) if call else _cdf(d1) - 1, "gamma": pdf / (s * iv * sq),
            "theta": (-s * pdf * iv / (2 * sq) - carry) / 365, "vega": s * pdf * sq}
