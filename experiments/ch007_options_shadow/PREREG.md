# CH-007: weekly shadow options challenger (registered 2026-12-04, before any data)

Shadow only: no order, no Champion ledger write, no real money. Owner-approved rules:

- Candidates: `options_shadow` rows with quality_eligible=1 and logged cost (max_loss) <= $100, created from 2026-12-07.
- Size 1 contract. One open trade per stock. Each logged row is used at most once.
- Entry: a fresh ask, within 15 minutes of the row being logged; skipped if ask*100 > $100 or bid/ask are unusable.
- Exit at the bid: underlying reaches the logged stock stop or target; otherwise 15 minutes before the close of the
  week's last trading day, or of the expiry day if earlier. A missing quote leaves the trade open for the next pass.
- Cost: $0.05 per contract per side, on top of crossing the spread.
- Checked every 5 minutes (Champion's full tracking pass). No daily loss limit, no cap on open trades.
- Weekly report (Mon-Fri): net P&L, win rate, worst trade, peak premium tied up, split by logged EV > 0.

## Limits of the evidence
Yahoo gives no quote timestamp for options: bid/ask may be stale or delayed, and fills assume the displayed quote
was obtainable. Results are estimates. Never pool them with Champion or stock-challenger results. No promotion to
anything from this test without several weeks, including losing ones, and a separate decision.
