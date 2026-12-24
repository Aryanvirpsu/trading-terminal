"""Frozen experiment definitions and promotion gates. Change = new version, never an edit in place.

Registered 2026-12-23 before any CH-009..CH-012 result was computed. CH-009/011 v2 the same day, after the first replay showed the
ledger's entry field is not a price (the correction lowers results). Data before FORWARD_START is development
(in-sample); only data from FORWARD_START on can pass gates C-F.
"""
from __future__ import annotations

import hashlib
import json

REGISTRY_VERSION = "1"
FORWARD_START = "2026-12-28"
MAX_COST = 100.0
FEE_PER_CONTRACT_SIDE = 0.05
STOCK_SLIPPAGE_PCT = (0.0, 0.05, 0.15)        # per side; the middle one is the headline
FILL_MODELS = ("natural", "pessimistic")      # buy ask / sell bid; then one extra cent against us each side
DTE_BUCKETS = ((1, 7), (8, 14), (15, 30), (31, 60))
HORIZONS = ("1h", "1d", "3d", "5d", "10d")

# observations = independent events (one per symbol per day); uncertainty resamples whole weeks
GATES = {
    "A": "data integrity: >=90% of requested option quotes two-sided and no replay uses data before its entry",
    "B": "mean net result per trade > 0 with natural fills (preliminary)",
    "C": ">=100 forward observations over >=10 weeks, and >= the size needed for 80% power on the observed variance",
    "D": "forward: lower bound of the week-bootstrap interval (Bonferroni over an experiment's variants) > 0",
    "E": "forward mean > 0 with pessimistic fills and in >=2 market regimes holding >=20 observations each",
    "F": ">=60 forward trading days with D and E still holding",
}
MIN_FORWARD_N, MIN_FORWARD_WEEKS, MIN_FORWARD_DAYS = 100, 10, 60


def _x(eid, hypothesis, eligibility, entry, contract, exits, sizing, start, success, failure, version="1"):
    return {"id": eid, "version": version, "hypothesis": hypothesis, "eligibility": eligibility, "entry": entry,
            "contract": contract, "exit": exits, "sizing": sizing, "capital": "shadow; premium <= $100 per contract",
            "risk": "long options or long stock only; no order is ever placed", "start": start,
            "metrics": "net/gross result, win rate, expectancy, profit factor, drawdown, week-bootstrap interval",
            "success": success, "failure": failure}


_OK = "gates A-F; passing never authorizes real money"
_NO = "forward interval upper bound < 0 with n >= 30, or gate C reached without passing D"

EXPERIMENTS = {e["id"]: e for e in (
    _x("CH-007", "The picker's single contract makes money on the logged decisions", "logged contract passes the strict "
       "check, cost <= $100", "ask within 15 minutes", "the picker's one contract", "stock stop/target or week end",
       "1 contract, one open per stock", "2026-12-07", _OK, _NO),
    _x("CH-008", "Choosing any passing contract beats the picker's one", "same decisions as CH-007", "ask within 15 "
       "minutes", "earliest expiry then nearest strike that passes", "same as CH-007", "same as CH-007",
       FORWARD_START, "beats CH-007 over the same weeks and gates A-F", _NO),
    _x("CH-009", "The engine's signals predict direction", "first signal per symbol per day, by action", "first traded "
       "price after the signal (v2: the ledger entry field is price x 0.997, not a price)", "underlying only", "fixed horizons 1h/1d/3d/5d/10d", "one unit per event", "2026-09-10",
       "TRADEABLE excess return over SPY > 0 and better than REJECT; gates A-F",
       "TRADEABLE is no better than REJECT or excess interval below 0", "2"),
    _x("CH-010", "Some days-to-expiry range loses less than the others", "TRADEABLE or MONITOR events watched by the "
       "recorder", "ask at first recorded quote", "per bucket: nearest strike that passes, cost <= $100",
       "stock stop/target or week end", "1 contract per bucket", FORWARD_START, _OK, _NO),
    _x("CH-011", "Another exit beats the current stop/target", "TRADEABLE events (stock replay); recorded contracts "
       "(option replay)", "identical entries for every policy: first traded price after the signal", "n/a", "see replay.STOCK_POLICIES / OPTION_POLICIES",
       "one unit per event", "2026-09-10", "a policy beats 'current' forward, paired by event; gates A-F", _NO, "2"),
    _x("CH-012", "The system overpays for options (implied above realized volatility)", "logged contracts with a "
       "two-sided quote", "as logged", "as logged", "n/a", "n/a", "2026-09-10",
       "descriptive: median implied minus realized volatility and spread cost, with limits stated", "n/a"),
)}


def fingerprint() -> str:
    blob = json.dumps([REGISTRY_VERSION, EXPERIMENTS, GATES, FORWARD_START, MIN_FORWARD_N, MIN_FORWARD_WEEKS,
                       MIN_FORWARD_DAYS, MAX_COST], sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()[:12]
