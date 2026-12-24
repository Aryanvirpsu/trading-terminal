# Options research engine (CH-009 to CH-012)

Code: `lab/edge/`. Definitions and gate thresholds: `lab/edge/registry.py` (fingerprinted in every report).
Shadow only: it reads the paper ledger read-only, writes `<data>/research/` and `<data>/reports/research/`,
and places no order.

- Recorder: from 2026-12-28, contracts for new TRADEABLE/MONITOR events, every 15 minutes for 5 sessions.
- Report: written at each session close from 2026-12-28. By hand, from `lab/`: `python -m edge.report`.
- History before 2026-12-28 is in-sample: it can describe, not pass a forward gate.

A change to any rule is a new version in the registry, never an edit of an old one's meaning.

## Known limits
- No historical option prices: CH-010 and option exits start empty.
- The free feed gives no per-contract quote time; a shown quote is assumed obtainable.
- No IV history, so no IV rank. Earnings dates are not stored.
- The ledger's `signals.entry` is price x 0.997 (bottom of the entry range). The engine ignores it and uses the
  first traded price after the signal.
- Signals in the same week and overlapping 10-day windows are correlated; week resampling only partly handles it.
