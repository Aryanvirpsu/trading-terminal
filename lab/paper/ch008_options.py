"""CH-008 shadow options challenger. Rules: experiments/ch008_options_any_contract/PREREG.md.

CH-007's entry and exit rules on the same logged decisions; only the contract differs: any contract the picker
looked at that passes the strict check, not just the one it kept. Writes only its own database. Never places an order.
Weekly report (from the lab/ directory): python -m paper.ch008_options
"""
from __future__ import annotations

import datetime as dt
import sqlite3
from contextlib import closing
from typing import Any, Dict, List, Optional

from . import ch007_options as base
from . import db
from . import shadow_log
from .canonical_bridge import evaluate_contract_quality

START = "2026-12-28"
NAME = "ch008_options.db"
MATCH_S = 300                   # how long before the logged row its contract list may have been saved


def pick(symbol: str, side: str, logged_at: dt.datetime) -> Optional[Dict[str, Any]]:
    """Earliest expiry, then closest to the money, among contracts passing the strict check and costing <= MAX_COST."""
    with closing(sqlite3.connect(shadow_log.path(), timeout=1)) as c:
        c.row_factory = sqlite3.Row
        rows = c.execute(
            "SELECT * FROM shadow_option_chain WHERE symbol=? AND option_type=? AND received_at="
            "(SELECT MAX(received_at) FROM shadow_option_chain WHERE symbol=? AND option_type=? "
            "AND received_at<=? AND received_at>=?)",
            (symbol, side, symbol, side, logged_at.isoformat(),
             (logged_at - dt.timedelta(seconds=MATCH_S)).isoformat())).fetchall()
    for r in sorted(rows, key=lambda r: (r["expiry"], r["strike"] if side == "CALL" else -r["strike"])):
        if r["ask"] is None or r["ask"] * 100 > base.MAX_COST:
            continue
        quality = evaluate_contract_quality(
            strike=r["strike"], underlying=r["underlying"], side=side, bid=r["bid"], ask=r["ask"],
            volume=r["volume"], open_interest=r["open_interest"], implied_volatility=r["iv"], delta=None,
            dte=r["dte"], quote_timestamp=r["quote_timestamp"], session_open=True,
            now=dt.datetime.fromisoformat(r["received_at"]))
        if quality.quality_pass:
            return {"expiry": r["expiry"], "strike": r["strike"]}
    return None


def candidates(today: str) -> List[Dict[str, Any]]:
    out = []
    for row in db.query("SELECT shadow_id, symbol, option_type, stock_stop, stock_target, created_at "
                        "FROM options_shadow WHERE session_date>=? AND session_date=? ORDER BY created_at DESC",
                        (START, today)):
        r = dict(row)
        side = "PUT" if str(r["option_type"]).upper().startswith("P") else "CALL"
        found = pick(r["symbol"], side, dt.datetime.fromisoformat(r["created_at"]))
        if found:
            # the logged EV belongs to the picker's contract, not necessarily this one
            out.append({**r, **found, "option_type": side, "ev_after_costs": None})
    return out


def step(now: Optional[dt.datetime] = None) -> Dict[str, int]:
    return base.step(now, name=NAME, candidates=candidates)


def report() -> Dict[str, Any]:
    """Per ISO week of entry."""
    return {week: base._stats(trades) for week, trades in base._by_week(NAME).items()}


if __name__ == "__main__":
    import json
    print(json.dumps(report(), indent=1))
