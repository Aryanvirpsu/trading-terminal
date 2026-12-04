"""Phone push (ntfy.sh) for new paper fills. Telemetry only: reads the ledger, never changes it.

Off unless <ledger dir>/runtime/ntfy_topic holds a topic name. Anyone who knows the topic can read the
messages, so it is a long random string kept on the host, never in git.
Send a test message (from the lab/ directory): python -m paper.alerts
"""
from __future__ import annotations

import os
import urllib.request
from typing import Any, Dict

from . import db

_LABEL = {"entry": "BOUGHT", "exit_stop": "SOLD at stop", "exit_target": "SOLD at target"}


def topic() -> str:
    try:
        with open(os.path.join(db._DATA_DIR, "runtime", "ntfy_topic"), encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def send(text: str) -> None:
    req = urllib.request.Request(f"https://ntfy.sh/{topic()}", data=text.encode("utf-8"),
                                 headers={"Title": "AVDI paper trade", "Priority": "high"})
    urllib.request.urlopen(req, timeout=5).close()


def notify_new_fills(state: Dict[str, Any]) -> int:
    """Send one message per fill newer than state['alert_rowid']. A failed send raises and is retried next call."""
    if not topic():
        state.pop("alert_rowid", None)       # re-enabling must not replay old fills
        return 0
    if "alert_rowid" not in state:           # first run: start from now, no history blast
        state["alert_rowid"] = db.query_one("SELECT COALESCE(MAX(rowid),0) AS n FROM fills")["n"]
        return 0
    rows = db.query("SELECT f.rowid AS n, f.quantity, f.price, o.symbol, o.side, o.intent "
                    "FROM fills f JOIN orders o ON o.order_id=f.order_id WHERE f.rowid>? ORDER BY f.rowid",
                    (state["alert_rowid"],))
    for r in rows:
        text = (f"PAPER {_LABEL.get(r['intent'], r['side'])}: {r['symbol']} "
                f"{r['quantity']:g} @ ${r['price']:.2f}")
        if r["intent"] == "entry":
            p = db.query_one("SELECT stop, target FROM positions WHERE symbol=? AND closed_at IS NULL", (r["symbol"],))
            if p and p["stop"] and p["target"]:
                text += f" | stop ${p['stop']:.2f}, target ${p['target']:.2f}"
        send(text)
        state["alert_rowid"] = r["n"]
    return len(rows)


if __name__ == "__main__":
    if not topic():
        raise SystemExit("no topic: write one to <ledger dir>/runtime/ntfy_topic")
    send("Test alert: AVDI phone alerts are working.")
    print("sent")
