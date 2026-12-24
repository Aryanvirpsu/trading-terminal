"""Read-only access to the ledger and shadow data, plus a daily-bar cache in the research database."""
from __future__ import annotations

import datetime as dt
import os
import sqlite3
from contextlib import closing
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from paper import db

ET = ZoneInfo("America/New_York")


def data_dir() -> str:
    return db._DATA_DIR


def ro(*parts: str) -> Optional[sqlite3.Connection]:
    p = os.path.join(data_dir(), *parts)
    if not os.path.exists(p):
        return None
    c = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=1)
    c.row_factory = sqlite3.Row
    return c


def rows(parts: tuple, sql: str, args: tuple = ()) -> List[Dict[str, Any]]:
    c = ro(*parts)
    if c is None:
        return []
    with closing(c):
        try:
            return [dict(r) for r in c.execute(sql, args)]
        except sqlite3.OperationalError:          # a table that does not exist yet
            return []


def ledger(sql: str, args: tuple = ()) -> List[Dict[str, Any]]:
    return rows((os.path.basename(db.db_path()),), sql, args)


def shadow(sql: str, args: tuple = ()) -> List[Dict[str, Any]]:
    return rows(("shadow", "shadow_candidates.db"), sql, args)


def research_db() -> sqlite3.Connection:
    d = os.path.join(data_dir(), "research")
    os.makedirs(d, exist_ok=True)
    c = sqlite3.connect(os.path.join(d, "research.db"), timeout=5)
    c.row_factory = sqlite3.Row
    c.executescript("""
        CREATE TABLE IF NOT EXISTS bars_d (symbol TEXT, day TEXT, o REAL, h REAL, l REAL, c REAL,
            PRIMARY KEY (symbol, day));
        CREATE TABLE IF NOT EXISTS watches (watch_id TEXT PRIMARY KEY, created_at TEXT, session_date TEXT,
            symbol TEXT, action TEXT, regime TEXT, underlying REAL, stop REAL, target REAL, side TEXT, until TEXT);
        CREATE TABLE IF NOT EXISTS watch_contracts (watch_id TEXT, expiry TEXT, strike REAL, side TEXT, bucket TEXT,
            PRIMARY KEY (watch_id, expiry, strike, side));
        CREATE TABLE IF NOT EXISTS option_quotes (ts TEXT, symbol TEXT, expiry TEXT, strike REAL, side TEXT,
            bid REAL, ask REAL, last REAL, volume REAL, open_interest REAL, iv REAL, underlying REAL, quote_time TEXT);
        CREATE INDEX IF NOT EXISTS ix_oq ON option_quotes (symbol, expiry, strike, side, ts);
        CREATE TABLE IF NOT EXISTS recorder_log (ts TEXT, requested INTEGER, returned INTEGER, two_sided INTEGER,
            errors INTEGER, seconds REAL);
    """)
    return c


def parse(ts: str) -> dt.datetime:
    d = dt.datetime.fromisoformat(ts)
    return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)


def fetch_daily(symbol: str, start: str) -> List[tuple]:
    import yfinance as yf
    h = yf.Ticker(symbol).history(start=start, auto_adjust=False)
    return [(symbol, i.date().isoformat(), float(r["Open"]), float(r["High"]), float(r["Low"]), float(r["Close"]))
            for i, r in h.iterrows()]


def refresh_daily(symbols, start: str = "2026-06-01", fetch=None) -> List[str]:
    """Refetch and replace (splits restate history). Returns the symbols that failed."""
    failed = []
    with closing(research_db()) as c:
        for s in sorted(set(symbols)):
            try:
                got = (fetch or fetch_daily)(s, start)
                if not got:
                    failed.append(s)
                    continue
                with c:
                    c.executemany("INSERT OR REPLACE INTO bars_d VALUES (?,?,?,?,?,?)", got)
            except Exception:
                failed.append(s)
    return failed


def daily(symbol: str, today: Optional[str] = None) -> List[Dict[str, Any]]:
    """Completed sessions only (`today` excludes a still-forming bar)."""
    today = today or dt.datetime.now(ET).date().isoformat()
    with closing(research_db()) as c:
        return [dict(r) for r in c.execute("SELECT * FROM bars_d WHERE symbol=? AND day<? ORDER BY day",
                                           (symbol, today))]


def intraday(symbol: str) -> List[Dict[str, Any]]:
    """5-minute bars with their END time (a bar is only known once it has closed)."""
    out = []
    for r in shadow("SELECT ts,o,h,l,c FROM shadow_bars_5m WHERE symbol=? ORDER BY ts", (symbol,)):
        start = parse(r["ts"])
        out.append({**r, "start": start, "end": start + dt.timedelta(minutes=5)})
    return out
