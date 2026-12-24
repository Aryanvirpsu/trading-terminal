"""Daily and weekly research report. From lab/:  python -m edge.report [--no-fetch] [--stdout]"""
from __future__ import annotations

import datetime as dt
import json
import os
from typing import Any, Dict, List

from . import data, options_research, signals
from .registry import EXPERIMENTS, FORWARD_START, GATES, REGISTRY_VERSION, fingerprint


def build(fetch: bool = True, now: dt.datetime = None) -> Dict[str, Any]:
    now = now or dt.datetime.now(dt.timezone.utc)
    today = now.astimezone(data.ET).date()
    evs = signals.events()
    failed: List[str] = []
    if fetch:
        symbols = {e["symbol"] for e in evs} | {"SPY"} | set(signals.SECTOR_ETF.values())
        failed = data.refresh_daily(symbols)
    rows = signals.evaluated(evs)
    rec = options_research.recorded()
    quotes = data.rows(("research", "research.db"), "SELECT COUNT(*) n, SUM(bid>0 AND ask>0) two FROM option_quotes")
    q = quotes[0] if quotes else {"n": 0, "two": 0}
    log = data.rows(("research", "research.db"), "SELECT SUM(requested) requested, SUM(returned) returned, "
                    "SUM(errors) errors, MAX(ts) last_at, MAX(seconds) slowest_s FROM recorder_log")
    week_ago = (today - dt.timedelta(days=6)).isoformat()
    positions = data.ledger("SELECT symbol,opened_at,closed_at,status,realized_pnl,exit_reason,mfe,mae FROM positions")
    equity = data.ledger("SELECT recorded_at,cash,equity,realized_pnl,unrealized_pnl,drawdown_pct FROM equity "
                         "ORDER BY recorded_at")
    report = {
        "generated_at": now.isoformat(timespec="seconds"), "session_date": today.isoformat(),
        "registry_version": REGISTRY_VERSION, "registry_fingerprint": fingerprint(), "forward_start": FORWARD_START,
        "experiments": EXPERIMENTS, "gate_definitions": GATES,
        "health": {"daily_bar_failures": failed, "recorder": log[0] if log else None,
                   "quotes_recorded": q["n"], "quotes_two_sided_share": round(q["two"] / q["n"], 3) if q["n"] else None},
        "account": {"latest": equity[-1] if equity else None,
                    "equity_curve": [[e["recorded_at"][:10], e["equity"]] for e in equity],
                    "closed_today": [p for p in positions if str(p["closed_at"])[:10] == today.isoformat()],
                    "closed_7d": [p for p in positions if p["closed_at"] and p["closed_at"][:10] >= week_ago],
                    "open": [p for p in positions if p["status"] == "open"]},
        "ch009": signals.analyse(rows), "options": options_research.trade_tests(),
        "ch010": rec["ch010"], "ch011_options": rec["ch011_options"], "contracts": rec["contracts"],
        "watched_events": rec["watched_events"],
        "ch011_stock": options_research.stock_exits(rows, today.isoformat()),
        "ch012": options_research.pricing(),
    }
    report["status"] = statuses(report)
    report["answers"] = answers(report)
    return report


def statuses(r: Dict[str, Any]) -> List[Dict[str, Any]]:
    """One line per experiment. Only forward data can move a status past "Collecting data"."""
    def line(eid, gate, note=""):
        return {"id": eid, "version": EXPERIMENTS[eid]["version"], "status": gate["status"],
                "forward_n": gate["forward_n"], "gates_passed": [g for g, ok in gate["gates"].items() if ok],
                "note": note}

    none = {"status": "Collecting data", "forward_n": 0, "gates": {}}
    buckets = max(r["ch010"].items(), key=lambda kv: kv[1]["gate"]["forward_n"])
    return [line("CH-007", r["options"]["CH-007"]["gate"]), line("CH-008", r["options"]["CH-008"]["gate"]),
            line("CH-009", r["ch009"]["gate"]), line("CH-010", buckets[1]["gate"], f"most observed: {buckets[0]} days"),
            line("CH-011", r["ch011_stock"]["gate"], f"best forward policy: {r['ch011_stock']['best_forward']}"),
            line("CH-012", {**none, "forward_n": r["ch012"]["all"].get("n", 0), "status": "Inconclusive"},
                 "descriptive only; all quotes so far")]


def _money(x):
    return "n/a" if x is None else f"${x:+.2f}"


def _ci(s):
    return f"n={s.get('n', 0)}, mean {s.get('mean')}, 95% interval {s.get('ci95') or 'not available'}"


def answers(r: Dict[str, Any]) -> Dict[str, List[str]]:
    opts, sig = r["options"], r["ch009"]["by_action"]
    ranked = sorted(((k, v["net"].get("total")) for k, v in opts.items() if v["closed"]), key=lambda x: x[1])
    a = r["account"]
    happened = [f"Stock paper equity ${a['latest']['equity']:.2f}; {len(a['closed_today'])} closed today, "
                f"{len(a['closed_7d'])} in 7 days, {len(a['open'])} open." if a["latest"] else "No account data."]
    happened += [f"{k}: {v['closed']} closed, {v['open']} open, net {_money(v['net'].get('total', 0))}."
                 for k, v in opts.items()]
    best = [f"Best: {ranked[-1][0]} {_money(ranked[-1][1])}. Worst: {ranked[0][0]} {_money(ranked[0][1])}."
            if len(ranked) > 1 else "Fewer than two option tests have closed trades; nothing to rank."]
    why, parts = [], []
    for k, v in opts.items():
        if v["attribution"]:
            x = v["attribution"]
            why.append(f"{k} ({v['attributed_trades']} of {v['closed']} trades, modelled): direction "
                       f"{_money(x['direction'])}, time decay {_money(x['time_decay'])}, volatility "
                       f"{_money(x['volatility'])}, spread {_money(x['spread'])}, unexplained {_money(x['unexplained'])}.")
        if v["closed"]:
            parts.append(f"{k}: at mid {_money(v['gross_at_mid'])}; spread and fees cost ${v['costs']:.2f}.")
    stops = [p for p in a["closed_7d"] if p["exit_reason"] == "exit_stop"]
    why.append(f"Stock paper: {len(stops)} of {len(a['closed_7d'])} closes in 7 days were stop-outs.")
    direction = [f"{action}: 5 days later minus SPY, {_ci(sig[action]['5d_vs_spy'])} (percent)."
                 for action in ("TRADEABLE", "MONITOR", "REJECT")]
    direction.append(f"TRADEABLE minus its own sector fund, 5 days: {_ci(sig['TRADEABLE']['5d_vs_sector'])} (percent).")
    significant = []
    for k, v in opts.items():
        significant.append(f"{k}: {v['gate']['status']} ({v['gate']['forward_n']} forward observations).")
    significant.append(f"CH-009: {r['ch009']['gate']['status']} ({r['ch009']['gate']['forward_n']} forward).")
    significant.append("History before " + FORWARD_START + " is in-sample and cannot pass any forward gate.")
    unknown = [f"Recorded contract paths: {r['watched_events']} events. CH-010 and option exits have no history "
               "before the recorder.", r["ch012"]["limits"],
               "Option quotes carry no per-contract timestamp; fills assume the shown quote was obtainable."]
    nxt = []
    if r["watched_events"] < 30:
        nxt.append("Let the recorder collect before reading CH-010 or option exits.")
    ci = sig["TRADEABLE"]["5d_vs_spy"].get("ci95")
    nxt.append("TRADEABLE signals show no excess return distinguishable from zero: test the signal before adding "
               "option variants." if not ci or ci[0] <= 0 else
               "TRADEABLE excess return is above zero in-sample: confirm it on forward data.")
    if r["health"]["daily_bar_failures"]:
        nxt.append(f"Daily bars failed for {len(r['health']['daily_bar_failures'])} symbols; check the feed.")
    return {"1. What happened": happened, "2. Best and worst": best, "3. Why trades lost": why,
            "4. Was direction right": direction, "5. Contract, cost, volatility, decay": parts or ["No closed trades."],
            "6. Statistically meaningful": significant, "7. Unknown": unknown, "8. Investigate next": nxt}


def markdown(r: Dict[str, Any], weekly: bool = False) -> str:
    out = [f"# AVDI {'weekly' if weekly else 'daily'} research report, {r['session_date']}",
           f"Shadow and paper only. Registry v{r['registry_version']} ({r['registry_fingerprint']}).", "",
           "| Experiment | Status | Forward observations |", "|---|---|---|",
           *[f"| {x['id']} v{x['version']} | {x['status']} | {x['forward_n']} |" for x in r["status"]], ""]
    for title, lines in r["answers"].items():
        out += [f"## {title}", *[f"- {x}" for x in lines], ""]
    return "\n".join(out)


def write(fetch: bool = True, now: dt.datetime = None) -> str:
    r = build(fetch, now)
    folder = os.path.join(data.data_dir(), "reports", "research")
    os.makedirs(folder, exist_ok=True)
    weekly = dt.date.fromisoformat(r["session_date"]).weekday() == 4
    names = [r["session_date"], "latest"] + (["week-" + r["session_date"]] if weekly else [])
    for name in names:
        with open(os.path.join(folder, f"{name}.json"), "w", encoding="utf-8") as fh:
            json.dump(r, fh, default=str)
        with open(os.path.join(folder, f"{name}.md"), "w", encoding="utf-8") as fh:
            fh.write(markdown(r, name.startswith("week-")))
    return folder


if __name__ == "__main__":
    import sys
    if "--stdout" in sys.argv:
        print(json.dumps(build("--no-fetch" not in sys.argv), default=str))
    else:
        print(write("--no-fetch" not in sys.argv))
