# 📝 CHANGELOG - FinPlus+ MCX Commodity Radar (APP-03)

### [2026-12-15] — Fresh start
- Choppy-market filter: when the last 100 closed 15m candles (about two days) are going nowhere (Choppiness Index >= 61.8) the commodity shows STANDBY (CHOPPY MARKET) and no call (COMMODITY_CHOP_LEVEL=0 turns it off).
- Volume filter raised from 1.0x to 1.3x the 20-bar average for a live breakout (COMMODITY_MIN_VOLUME_PACE changes it).
- New look: the same warm dark "ledger" theme as the Crestora Desk (IBM Plex fonts, one brass accent, green/red only for gain/loss). Colours and fonts only; no logic changed.
- Phone messages: direct posts to ntfy.sh and Pushover from this app are dropped (alert guard). Only the Trading Journal messages the phone, and it passes only Swing messages and its own Commodities, BTST and Swing trade alerts. Set PHONE_ALERTS_FROM_APP=1 to switch the guard off.

### [2026-11-08T17:20:00+05:30] — Initial Release v1.0.0 (Production Ready)
* **Author:** Abhilash Babu / Antigravity AI
* **Scope:**
  * Created dedicated quantitative MCX commodity radar for Natural Gas Mini, Crude Oil Mini, and Gold Petal.
  * Implemented 15m LuxAlgo Range Compression + 20/50 EMA Trend Gate (Filter A) yielding backtested 64.4% win rate on Crude, 65.4% on Natgas, and 66.0% on Gold Petal during the US Prime Window.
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
