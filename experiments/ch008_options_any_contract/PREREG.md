# CH-008: shadow options, any passing contract (registered 2026-12-23, before any counted data)

Shadow only: no order, no Champion ledger write, no real money. Owner approved building it.

Question: does choosing from every contract the picker looked at, instead of only the one it kept, change results?

- Same logged decisions (`options_shadow` rows) as CH-007, from 2026-12-28, whether or not the picker's contract passed.
- Contract: from that decision's saved list (`shadow_option_chain`, at most 5 minutes older), the earliest expiry and
  then the strike closest to the money that passes the canonical contract check and costs <= $100 at the ask.
- Entry, size, one open trade per stock, exits, costs and no loss limit: identical to CH-007 (same code).
- Weekly report (Mon-Fri): net P&L, win rate, worst trade, peak premium tied up.
- Compare with CH-007 only over weeks from 2026-12-28. Never pool the two or anything else.

## What had been seen
An in-sample look at 2026-12-09 to 12-23 (stock +0.31R on 9 picker-missed trades vs 0.0R on 14 others; option P&L
could not be priced for most) led to this test. None of that data counts toward it.

## Limits of the evidence
As CH-007: no option quote timestamp per contract, so bid/ask may be stale or delayed, and fills assume the displayed
quote was obtainable. Greeks for the check are modelled. No promotion without several weeks, including losing ones,
and a separate decision.
