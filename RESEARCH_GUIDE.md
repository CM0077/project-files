# Research controls

Scope is NSE cash EQ shares in the private Upstox view. No orders. The existing Nifty LONG requirement stays in place for BUY. The 09:20 opening momentum check, 09:35 first confirmed breakout and 14:30 entry cutoff are strategy settings.

## Operational evidence

The first 60 names are used before 09:35 IST. The full shortlist is capped at 270. The owner client spaces five-minute candle requests by at least 0.32 seconds and caps candle requests at 1,900 per rolling 30 minutes. Provider throttling pauses minute requests for 4, 8 or 16 minutes. Scheduled checks resume with fresh bars after the pause. A complete benchmark and at least 60% usable stock data are required. WATCH is independent of Nifty direction from 09:30. Compare the stock and index percentage changes since their respective previous closes. Relative volume uses matching five-minute windows over up to 20 prior sessions, with at least 10 required.

Each automated run records an acknowledgement after a successful owner publication. A second write stores the receipt privately. A fresh bar, adequate coverage and acknowledgement within 180 seconds are required for a timely mark. Missing slots, WAIT and late results break the streak. The 20-session counter evaluates 63 boundaries per regular session. A manual one-shot scan cannot earn a receipt. A backup with opening_backup enabled runs the monitored loop. The first partial deployment day can be incomplete.

The owner tab flags an overdue scan and uses the existing optional browser notifications. Separate GitHub jobs check receipts at 09:24 and 14:38 IST. A failed check appears in Actions. Delivery of GitHub notifications depends on account settings. A delayed GitHub scheduler can delay both checks. Neither a countdown nor a green build certifies market-data quality.

## Research conventions

Active BUY outcomes and hypothetical candidates stay separate. All existing stock tests must pass. Neutral trials require at least 1 percentage point of relative strength and 2x relative volume. Bearish trials require 2 points, 2.5x volume and ADX of at least 25. These are experimental thresholds. Weekly trend and EMA 200 remain part of the independent Delivery strategy.

Assume one share, next complete bar open after receipt for Intraday or next regular session open for Delivery. Skip gaps through the entry bracket. Exit on the first stop or T1, otherwise at session end or the twentieth subsequent Delivery session. Gap stops use the open. Limit upside on target gaps to T1. Same-bar collisions with unknown order, missing bars and unverified liquidity are excluded from measured net results. Slippage is 5 basis points per side and estimated all-in fees are 10 basis points per side. This illustrative cost model cannot reproduce a broker contract note, exact taxes, fixed costs, partial fills or order-book liquidity.

The median-score experiment uses at least 20 training dates and 60 measured trades. It tests later entries after the training exits, then a second later paper block after validation exits. Each block requires 10 dates, 20 observations and 10 retained trades. Require positive average net returns above baseline twice before manual review. This retrospective calculation is recomputed on retained history. Preserve proposals separately for prospective evaluation. No automatic promotion. Read the experimental-trade aggregates separately. The +2% and +5% price excursions are distinct from net returns.

## Exchange references checked 16 December 2026

- [NSE regular sessions](https://www.nseindia.com/static/market-data/market-timings) and [2026 capital market calendar](https://nsearchives.nseindia.com/content/circulars/CMTR71775.pdf). The closing bar is a continuous-session reference. Special sessions need separate validation. Unverified years remain disabled.
- [NSE tick sizes](https://nsearchives.nseindia.com/content/circulars/CMTR67133.pdf) and [Upstox instruments](https://upstox.com/developer/api-documentation/instruments/). Align research levels to recognized master increments when available. Unknown increments leave indicative values only.
- [Price bands and surveillance](https://www.nseindia.com/static/market-data/price-bands-surveillance-actions). OHLCV cannot verify current bands, suspensions, corporate actions or broker eligibility. Check current exchange notices separately.
- [Upstox API limits](https://upstox.com/developer/api-documentation/rate-limiting/). Keep one owner scanner active. A new cold run competes for quota with a running session.

## Owner research panels

The 270-stock cap and existing BUY gates are unchanged. No new market calls are required. Intraday direction compares the open and close of the most recent fully completed 5-, 15- and 30-minute blocks from 09:15. Delivery compares 5- and 20-session changes and ranks the 20-session excess return over Nifty among entries with matching dates. Experimental reference zones start at resistance and extend 0.5 ATR intraday or 0.75 ATR daily. A return below resistance after a close above it is marked as a failed breakout. These annotations do not change the trading rules.

CMF uses up to 20 bars, weighting each close's location within the high-low range by volume. OBV change adds volume on higher closes and subtracts it on lower closes. Both require five bars. Neither identifies counterparties. Sector rotation compares two recent 15-minute or five-session returns, with session change ranked against Nifty. Macro and headline labels show event categories with no directional assumptions. Optional calculator inputs are local and are never used in live decisions.

The model fits a regularized logistic regression of positive simulated net outcomes on the strategy's setup score separately by mode. Each five-entry-date test block excludes training exits at or after the first test date. It needs 20 prior dates, 60 trades and at least 10 examples of each outcome. Display requires three folds and 60 held-out trades with lower Brier error than prior positive frequency. Forward forecasts are retained with their training cutoff. After 30 measured prospective predictions, an underperforming model pauses. Selection bias, repeated observations, ignored fees outside the illustrated assumptions, missed fills and slow publication can affect the results. The model measures only recorded and resolved paper BUY outcomes. It cannot estimate the prospects of unselected stocks. The display is descriptive and does not authorize any execution.

## Opening and research extension

The owner workflow requests an 08:49 IST start to allow for scheduler delays. It still uses only completed bars from 09:20 onward. If started at 09:20–09:22, try the opening immediately before preloading later history. The opening pool remains 60 stocks, expanding to 270 for regular scans. Archive only real receipts. Check the first 09:20 publication and the full streak independently.

The Performance section uses two independent historical samples. The 16 symbols are fixed in provider_extra.py. Delivery checks up to 60 sessions ending 20 sessions before the latest close. Intraday checks the previous four available dates at 10:30, with an assumed publication delay of 100 seconds. The sample is not historical index membership. The replay is descriptive and excluded from training and prospective validation. Portfolio limits use a fictional ₹100,000 basket at each scan, with 20% allocation per name, 0.5% planned risk per name and 1.5% aggregate. Positive return correlations of 0.75 or more and missing history exclude candidates. This is not an account exposure monitor.

Additional data requires the scoped owner Worker in share-key/private-worker.mjs. Its authenticated read route allows only fixed GET endpoints. It does not accept a caller URL. After opening, quote snapshots cover up to eight signals, watches and active names plus the nearest Nifty future. Options use nearest expiry every 15 minutes and after close. Annual consolidated data uses common reporting periods for up to eight Delivery names. BSE compares returned positive-volume quotes by ISIN across up to 270 NSE names. This is not an all-BSE universe. Quote imbalance is displayed liquidity only. Failed or absent feeds cannot alter the NSE rules. No account, holdings or orders are requested.

## Prospective BUY filter

The owner Performance view compares the existing BUY list with a fixed, experimental filter. Version `confirmation-1` is stored at the first acknowledged Intraday BUY or first new Delivery record per symbol and date. A repeated signal retains that assessment. Earlier records remain untracked. Results are kept separate by mode, and no rule is automatically promoted.

The filter requires all of these conditions.

- Intraday needs the latest completed 5, 15 and 30 minute candles to close above their opens. Delivery needs positive 5- and 20-session returns.
- The stock must outperform Nifty over the session for Intraday or over 20 sessions for Delivery. At least half of the evaluated shares must have advanced.
- Chaikin money flow and the change in on-balance volume must both be positive. The close must be above resistance within the existing ATR zone.
- The estimated gain at target one must cover the estimated loss at the stop after doubling the assumed 0.05% slippage and 0.10% fees on each side.

A missing input produces an incomplete assessment. For instance, the 09:20 scan cannot yet have a completed 30-minute candle. Reward and risk use the signal levels. Break-even is the stop loss divided by the sum of the loss and the target gain, assuming only those two possible exits. A target that fails to cover costs has no profitable break-even point. These estimates exclude gaps and time exits.

The actual paper result uses the existing next-bar model. Cost sensitivity reprices the same exits using double friction and leaves the event order unchanged. The comparison lists all tracked BUYs, complete records, retained records, exclusions and incomplete assessments. The means weight closed trades equally. No fills, ambiguous bars and unresolved outcomes remain visible. Model evaluation excludes duplicate symbol-days, invalid training cutoffs, invalid probabilities and results from a different paper simulator.

Within retained history, the first 20 signal dates form validation. The next 20 start strictly after validation exits. Each block needs at least 30 closed assessments with complete inputs, including 10 retained across five or more dates and 10 excluded. Unresolved comparable rows defer review. The retained average must be positive and beat the full comparable average at both cost levels in both blocks. Review also needs scrutiny of coverage, ambiguous bars, market regimes and correlated positions. These thresholds are research choices. They establish neither statistical significance nor future profitability.

## Supplemental observations

The nearest Nifty strike uses the common spot quote for the selected expiry. Missing sensitivities stay unavailable. The equity depth check estimates crossing both sides of up to five displayed levels using whole shares based on ₹20,000 at the best ask. Costs are in basis points of the midpoint, before fees. It never assumes undisplayed liquidity. Profit growth uses a positive prior annual profit, net margin uses positive revenue and the cash gap is operating cash flow less net profit. These observations use existing read-only snapshots. They do not feed historical training or the live BUY conditions.
