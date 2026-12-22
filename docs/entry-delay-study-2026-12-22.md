# Entry-delay study, 2026-12-22

Where the price move goes between the previous close and the first price the desk could buy at.
Analysis only. Rules were fixed before any split was computed (copied below, SHA-256
`70ca46d734e3ab3e5822055f632813e914f33d68a3b6097a442f14c43cf21a4d`).
**Outcome: no delay within the desk's control passed, so no speed change.**

## Result

246 ideas, Sep 8 to Dec 21, 2026. Percent per idea in excess of SPY over the same minutes.

| Step | Mean | 95% CI | Without 5 biggest | Median time |
|---|---|---|---|---|
| Overnight: previous close to 09:30 open | +1.33 | +0.41 to +2.25 | +0.98 | |
| Open to first suggested by discovery | +0.23 | −0.27 to +0.78 | +0.11 | 113 min |
| Suggested to the run that used it | +0.04 | −0.15 to +0.25 | −0.03 | 0 min |
| Research run | −0.00 | −0.04 to +0.04 | −0.02 | 3 min |
| Finished idea to buyable price | +0.20 | −0.00 to +0.43 | +0.03 | 18 min (assumed) |
| **Total** | **+1.82** | +0.72 to +2.97 | +1.07 | |

- The overnight part is concentrated in ideas with same-day news: +3.65% on 70 ideas. The largest
  gaps are takeovers, trial results and similar news released outside market hours.
- When the news was dated before the research day, buying at 09:45 instead of the real entry time
  would have gained +0.06% (95% CI −0.31 to +0.46, 158 ideas).
- Real wait from finished idea to the autotrader's check: median 14 minutes, p90 21.

## After a buyable entry

| Ideas | 5-session excess over SPY | 95% CI |
|---|---|---|
| All (225) | +0.32% | −0.84 to +1.52 |
| Without the 5 best | −0.27% | |
| Both reviewers approved (26) | +0.02% | −3.47 to +3.39 |

The 26 approved ideas had already moved +4.9% before entry (95% CI +0.7 to +10.0).

## Limits

- Ideas are partly found because the stock moved, so pre-entry gains are an upper limit on what
  faster discovery could earn.
- Discovery run files start Oct 22; before that "suggested" equals the run start.
- Most news times are dates only. Before-hours prices were not tested.
- Three ideas from the Nov 26 holiday are left out of the split but included in the after-entry
  figures. Three others left the market within 5 sessions and have no after-entry result.
- One change after the first run: duplicates on one entry day were removed and trading-day ideas
  preferred over holiday ones. No segment changed by more than 0.02 and no verdict changed.

## Registered rules

> # Pre-registered: where the pre-entry move goes (written before any split was computed)
>
> ## Already seen
> - Total on 182 ideas: +1.27% excess over SPY between the research-file price (previous close) and a buyable price, 95% CI +0.16 to +2.44.
> - Counts only: ideas by hour, news-date precision (most news times are date-only), one day of the run log. No price split of any kind.
>
> ## Sample
> - MAIN: every idea in the exit study (results.json; one per symbol per day, volume >= 400k, valid levels), Sep 8 - Dec 21.
> - MATCH: the subset behind the 1.27% figure, to confirm the parts add up to it.
> - Drop an idea if its saved price differs by more than 1% from the split-adjusted daily close of the same date.
>
> ## Clock points for each idea (New York time, regular hours only)
> - P0 previous close (saved price) ; P1 09:30 open on the research day
> - P2 first discovery run that day suggesting the symbol (runs exist from Oct 22; before that P2 = P3)
> - P3 start of the run that produced the idea ; P4 idea finished (researched_at)
> - P5 buyable: 18 minutes later, not before 09:45, next session if within 30 minutes of the close
> Price at a time = open of the first consolidated 5-minute bar at or after it. Times outside the session collapse to the nearest open.
>
> ## Segments, each in % excess over SPY for the same minutes
> OVERNIGHT P0-P1 | FOUND LATE P1-P2 | WAITED P2-P3 | RESEARCH P3-P4 | ORDER P4-P5 (reported separately when it rolls to the next session)
>
> ## Rule: a segment is worth a fix only if ALL hold on MAIN
> 1. it is within our control (not OVERNIGHT); 2. mean >= +0.30% per idea;
> 3. symbol-clustered 95% CI lower bound above 0 (10,000 draws, seed 1); 4. positive in both halves by date.
> Otherwise: recommend no speed change.
>
> ## Report only
> Minutes spent per segment; median and mean without the 5 largest; split by news date (same day / previous session / older);
> move between the news and the previous close; earlier-day suggestions of the same symbol;
> real autotrader delay versus the 18-minute assumption; 5-session result after entry by size of pre-entry move.
>
> ## Known bias, to be stated with the result
> Ideas are partly found BECAUSE the stock already moved. A gain before discovery is therefore an upper limit on what faster discovery could earn, not an estimate of it.
