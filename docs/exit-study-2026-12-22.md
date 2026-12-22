# Exit study, 2026-12-22

Offline replay of past ideas under different stops, targets and holding periods. Rules were
written before any variant was run (copied unchanged below, SHA-256
`38d1f55d1c15756c83c9edeecd3fcb5625966811cc88548112b6c54c4c0cb052`). **Outcome: no variant
passed, so no trading rule changes.**

## Result

206 ideas, 166 symbols, 14 entry weeks (Sep 8 – Dec 7, 2026). Dollars per idea, after costs,
in excess of the same dollars in SPY over the same minutes.

| Variant | Excess | vs current | Holm p | Half 1 / half 2 | Win rate | Avg size | Verdict |
|---|---|---|---|---|---|---|---|
| B0 current rules | −1.70 | | | | 38% | $551 | |
| V1 stop 2.0×ATR | −0.26 | +1.44 | 0.89 | +2.59 / +0.28 | 42% | $417 | no |
| V2 stop 2.5×ATR | −0.55 | +1.15 | 0.89 | +3.53 / −1.23 | 43% | $346 | no |
| V3 stop checked near close | −0.46 | +1.24 | 0.89 | +2.81 / −0.32 | 42% | $294 | no |
| V4 time exit only | −0.34 | +1.36 | 0.89 | +4.88 / −2.16 | 43% | $294 | no |
| V5 pullback entry | −0.25 | +1.45 | 0.89 | +4.50 / −1.60 | 34% | $551 | no |
| V6 current, max 5 sessions | +0.08 | +1.78 | 0.64 | +2.38 / +1.18 | 48% | $551 | no |
| V7 2.5×ATR, max 5 sessions | +1.37 | +3.07 | 0.24 | +4.92 / +1.22 | 52% | $346 | shadow-track |
| V8 time only, max 5 sessions | +0.78 | +2.48 | 0.64 | +5.11 / −0.15 | 51% | $294 | no |

- 95% CI, symbol-clustered: current rules −6.5 to +3.2; V7 −1.4 to +4.1. Neither is
  distinguishable from simply holding SPY.
- V7 without its five best improvements: +1.96 per idea instead of +3.07.
- On the 26 ideas both reviewers approved, current rules did better than V7 (+4.30 vs +1.06).
  Too few to conclude anything, but it is a reason not to switch.
- Smallest gain this sample could reliably detect: about $3–5 per idea.

**Correction, same day:** the 206 ideas include two duplicates (DELL and CRWD, each entered twice
on one day from ideas on neighbouring days). Without them (204 ideas) current rules are −1.94, V7
is +1.15 (+3.09 vs current, 95% CI −0.15 to +6.35) and still nothing passes. The table is as first run.

## Follow-up

First published here as +0.8% after a buyable entry, which counted those two large winners twice.
Corrected and extended in [entry-delay-study-2026-12-22.md](entry-delay-study-2026-12-22.md): +0.3%.

## Checks

- Simulator reproduced 25 of 25 real broker stop and target exits; median price error 10 bps.
- Current rules recomputed with separate code: 232 of 232 completed trades match to the cent.
  V7: all primary-sample trades match; 11 later trades differ only in how unfinished ones are valued.

## Limits

- 13 weeks, one market regime, overlapping trades. The 5-session idea came from this same data.
- Bars cannot show queue position or partial fills. All qualified ideas are included, not only
  the ones reviewers approved.

## Registered rules

> # Pre-registered study: stops, targets and holding period (written before any variant was simulated)
>
> ## Already seen before writing this (not blind)
> - The real closed paper trades (mostly stopped out; stops average about -6.3%).
> - Close-to-close averages for past ideas: about +1.85% vs SPY at 5 sessions, about 0 by 10. So the 5-session
>   variants below were suggested by this same data and are NOT independent evidence.
>
> ## Sample
> - Every qualified dossier since 2026-09-08, first per symbol per New York day.
> - Kept only if the desk could trade it today: 40-session average volume >= 400k, price $1-$1,250, production levels
>   available, reward/risk >= 1.6. Production code derives the levels (autotrader.derive_technical_levels).
> - PRIMARY: entry on or before 2026-12-07 (at least 10 sessions of data). Trades still open when data ends are
>   valued at the last price, identically for every variant; the count is reported.
>
> ## Entry and prices
> - Entry time = research time + 18 min, not before 09:45 ET nor after 15:30 ET; otherwise 09:45 next session.
> - Consolidated (SIP) 5-minute regular-hours bars, split-adjusted. Buy at the next bar's open + 5 bps.
> - Stops fill at the lower of stop and bar open, less 10 bps. Targets need a trade 1 cent through; no price improvement
>   except a gap open. If one bar touches both, the stop is assumed first. Time exits 22 min before the close, less 5 bps.
> - Confirmed earnings: exit 22 min before the close of the session before the report (production rule).
>
> ## Sizing (same planned risk for all)
> - Whole shares = floor(min($40 / stop distance, position cap / price)); cap $750, or one share up to $1,250.
>   Zero shares = no trade = $0.
>
> ## Variants
> - B0  current: production stop, target, planned exit date
> - V1  stop 2.0 x ATR, same reward/risk ratio
> - V2  stop 2.5 x ATR, same reward/risk ratio
> - V3  production stop checked only near the close; broker disaster stop 3 x ATR (sized on that); same target
> - V4  time exit only: 3 x ATR disaster stop, no target
> - V5  pullback: limit 0.5 x ATR below the signal price, next session only; unfilled = $0
> - V6  B0, held at most 5 sessions
> - V7  V2, held at most 5 sessions
> - V8  V4, held at most 5 sessions
> V1/V2 never tighten a production stop that is already wider.
>
> ## Primary metric
> Mean dollars per idea in excess of holding the same dollars in SPY over the same minutes. Paired against B0.
>
> ## Pass rule (all four)
> 1. Improvement of at least $2 per idea (0.05 of planned risk).
> 2. One-sided p < 0.05 after Holm correction over the 8 variants, in BOTH a symbol-clustered and an entry-week-clustered
>    bootstrap (10,000 draws, seed 1).
> 3. Improvement positive in both halves of the sample split by entry date.
> 4. Mean of the worst 5% of trades no worse than -$60.
> All four = put to the owner as a rule change. Only 1, 3 and 4 = shadow-track forward, no change. Otherwise keep current rules.
>
> ## Simulator check, must pass before variants are run
> Replay real trades from their real fill time, price, stop and target: at least 90% of broker stop/target exits must give the
> same exit type on the same session or one session either side, with median exit price error <= 50 bps.
>
> ## Report only, never used for choosing
> Both-reviewers-approve subset, by setup type, raw dollars, win rate, average hold, fully completed trades only.
