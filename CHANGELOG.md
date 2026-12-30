# 📝 CHANGELOG - FinPlus+ MCX Commodity Radar (APP-03)

### [2026-12-30] — Card look
* New card look, shared by all the apps: black page, charcoal cards, brass buttons, green cards for gains and red for losses, with an arrow so colour is not the only sign. Looks only: no figure, rule, link or page changed. Launch pad: each app is a card with a status line and an Open button. The links are the same.

### [2026-12-28] — Launch pad page at /launch (Abhilash's OK of 28-Dec)
* **Added:** `/launch` serves `frontend/launch.html`, a plain page of links to the other apps. It uses no market data and no login. Nothing else changed.

### [2026-12-28] — 2027 MCX holidays
- 2027 full-day and morning-closed dates added. MCX closes at 17:00 on 1 Jan 2027 (evening session off).

### [2026-12-26] — No made-up numbers (Abhilash's OK of 26-Dec)
- The gateway line shows the real broker connection and the time of the last price; older than 2 minutes reads STALE.
- A missing price, average, range, day high, low or change reads NO DATA. It is no longer 0 or a copy of the last price.
- Margins read NO DATA: the old figures were typed in by hand. EIA, session and option labels stay blank until the real status arrives.
- When the broker's contract list fails, the last real list is kept and the broker is asked again after 10 minutes. The old saved copy is used only if there is nothing else, and the page says so.
- Win rate claims from small tests are removed.
- New test file tests/test_no_made_up_numbers.py. Backup: branch backup/before-no-made-up-numbers-2026-12-26.

### [2026-12-22] — Crude EMA cross replaces the Crude BTST test
- The 11:45 PM Crude BTST entry (sell below / buy above the 20-day average, 3% stop, out the next night) is removed: four paper trades, all sells in a rising market, all lost (Rs 5,180 before charges).
- New paper test `CRUDEOILM EMA-TEST`: on closed 30-minute candles, buy when the 20 EMA crosses above the 50 EMA, sell when it crosses below. The Journal exits on the reverse cross, or at a 2% safety stop. MCX_CRUDE_EMA_TEST=0 switches it off.
- The breakout and trend tests are unchanged.

### [2026-12-17] — Breakouts wait for a confirming 15-minute candle
- A live breakout no longer sends a pick to the Journal at once. It is marked "waiting for confirmation".
- The breakout candle must close beyond the box, and the next 15-minute candle must close in the same direction (green for a buy, red for a sell) and open at or above the breakout candle's high (at or below its low for a sell). Otherwise the pick is cancelled.
- Entry is the confirming candle's close; stop and target use the same rule as before. Waiting, confirmed and cancelled are logged.
- COMMODITY_CONFIRM_LEVEL=close compares with the breakout candle's close instead of its high / low.
- The 5-minute breakout tests, the trend test and the Crude BTST test are unchanged.

### [2026-12-16] — Choppy-market filter removed
- The choppy-market filter does not apply to commodities and is removed. The 1.3x volume filter stays.

### [2026-12-15] — Fresh start


- Volume filter raised from 1.0x to 1.3x the 20-bar average for a live breakout (COMMODITY_MIN_VOLUME_PACE changes it).
- New look: the same warm dark "ledger" theme as the Crestora Desk (IBM Plex fonts, one brass accent, green/red only for gain/loss). Colours and fonts only; no logic changed.
- Phone messages: direct posts to ntfy.sh and Pushover from this app are dropped (alert guard). Only the Trading Journal messages the phone, and it passes only Swing messages and its own Commodities, BTST and Swing trade alerts. Set PHONE_ALERTS_FROM_APP=1 to switch the guard off.

### [2026-11-08T17:20:00+05:30] — Initial Release v1.0.0 (Production Ready)
* **Author:** Abhilash Babu / Antigravity AI
* **Scope:**
  * Created dedicated quantitative MCX commodity radar for Natural Gas Mini, Crude Oil Mini, and Gold Petal.
  * Implemented 15m LuxAlgo Range Compression + 20/50 EMA Trend Gate (Filter A) . (Win rates of 64.4%, 65.4% and 66.0% were claimed here: UNPROVEN, no saved test result was found.)
  * Built `EIACalendarShield` protecting against weekly inventory volatility spikes on Wednesdays and Thursdays at 8:00 PM IST.
  * Built `MCXSessionClock` tracking 14-hour MCX trading phases and enforcing mandatory 23:15 IST intraday square-off.
  * Built dark glassmorphic web cockpit on port `:8002` and Desktop Floater HUD.
  * Connected NTFY mobile push alerts to `ntfy.sh/Finplus-Commodity`.
  * Verified 100% test pass rate in `tests/test_commodity_radar.py`.


## [1.0.1] - 2026-12-01
### Changed
- Never logs in to INDmoney itself; collects the token only from the FinPlus token keeper (finplus-personal-finance). Login only if INDMONEY_AUTH_ROLE=master.
- No built-in fallback ADMIN_TOKEN password. Runs without INDmoney login details.
- Real 15m candles from documented INDstocks endpoint /market/historical/15minute (epoch ms); removed synthetic "rolling bars" that fed fake data to the strategy.
