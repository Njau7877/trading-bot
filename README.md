# Trading Bot (Paper Mode)

A paper trading bot built on the Top 1% Trader Course. It reads public candles, runs
four strategy playbooks, manages a paper position, and stops itself on risk limits.

It does not place real orders. It does not promise profit. Paper results are not
proof of future results.

## What it does

- Three paper markets: crypto (Coinbase, Binance, ccxt or Yahoo), forex and gold (Yahoo, then Swissquote for live quotes and Coinbase PAXG for gold candles), and binary options (paper expiry and payout).
- Five strategy choices: trend pullback, range breakout, breakout retest, mean reversion, and `auto` (picks the best setup for the current market regime).
- Long and short signals, ATR-based stops, 2R targets, partial profit at 1R, breakeven stop, trailing stop under the 20 EMA.
- Indicators: EMA 20/50, RSI, ATR, Bollinger Bands, MACD, Stochastic, ADX and volume context.
- Real-time engine: live price quote (Binance and Coinbase for crypto, Yahoo and Swissquote for forex and metals), live open P&L in R, and live stop, target and binary expiry checks between candles.
- Market demand: buyer and seller pressure from price action and volume, plus volume surge and momentum. Shown as a 0 to 100 score and a label.
- Setup score: every setup gets a 0 to 100 confluence score and a grade (A to D) from regime, ADX, RSI, MACD, volume, demand and higher-timeframe direction.
- Market scanner: scans every symbol in the current market, scores all setups and ranks the strongest first.
- Multi-timeframe filter (Module 09): the higher timeframe sets direction. Never trade against it.
- Risk guards (Module 12): daily (3R), weekly (6R) and monthly (10R) loss limits, plus runaway-order and API-error guards.
- Binary paper contracts with expiry in candles, payout percentage, win/loss/tie settlement and manual close.
- Web dashboard to switch market, symbol, timeframe, strategy, binary expiry and payout, scan all strategies, scan the whole market, and watch live price, demand and open P&L. Live data refreshes every 3 seconds; the server checks stops and targets every 5 seconds (`REALTIME_SECONDS`).
- Backtester with fees, stop, target, partials and higher-timeframe filter.
- Risk of ruin calculator: losing streak odds, drawdown, recovery math, Kelly.
- Trade journal (Module 06 template).
- Live trading skeleton in `live.py` (locked by default, testnet first).

## Quick start

```
# One check now (needs internet for the public candle feed)
python3 bot.py --once

# Pick a strategy
python3 bot.py --once --strategy range_breakout

# Pick a market (crypto, forex, binary)
python3 bot.py --once --market forex --symbol EUR/USD --strategy auto
python3 bot.py --once --market binary --symbol EUR/USD --expiry 2 --payout 0.85

# Paper trade in a loop (default every 60 seconds; Ctrl+C stops it)
python3 bot.py --loop --interval 60

# Offline run from a CSV file
python3 bot.py --once --csv btc_1h.csv

# Higher timeframe filter
python3 bot.py --once --csv btc_1h.csv --htf-csv btc_4h.csv

# Backtest all 4 strategies
python3 backtest.py --csv btc_1h.csv --all

# Risk of ruin
python3 risk_of_ruin.py --win-rate 0.4 --avg-win 2.5 --avg-loss 1.0
```

No install and no API keys are needed for paper mode. The bot uses public feeds and
tries the next one when a feed fails:

- Crypto quotes: Binance, then Binance.US, then Coinbase, then Yahoo.
- Forex and gold quotes: Yahoo, then Swissquote (live bid and ask), then gold-api
  for gold or Frankfurter (ECB) for currencies.
- Crypto candles: Coinbase, then Binance, then ccxt (optional), then Yahoo. Coinbase
  has no 30m, 2h or 4h candles, so the bot builds them from 15m and 1h candles.
- Forex and gold candles: Yahoo first. If Yahoo is blocked (for example on a US cloud
  server), gold uses Coinbase PAXG (Pax Gold: one token tracks one troy ounce of gold)
  for intraday candles, and currencies use Frankfurter daily ECB candles on the 1d
  timeframe only. The bot does not label daily candles as hourly candles.
- Each scanner row shows the candle feed it used, for example `Yahoo 1h`,
  `Coinbase PAXG 1h (gold proxy)` or `Frankfurter daily (ECB)`.

Set `REALTIME_SECONDS` (default 5) to change the live check interval on the server.

## Files

- `bot.py` - the bot (strategies, real-time quotes, demand, scoring, scanner).
- `backtest.py` - backtest on a CSV.
- `risk_of_ruin.py` - risk of ruin calculator.
- `journal.py` - append one trade to trade_journal.csv.
- `live.py` - live trading skeleton (locked).
- `test_bot.py` - tests. Run with `python3 test_bot.py`.
- `paper_state.json` - created on first run. Keeps the day's count across restarts.
- `bot_log.csv` - one row per event.
- `trade_journal.csv` - one row per trade.

## Safety rules (read before you run)

1. Paper trade first. Real money only after 30 paper trades with positive expectancy.
2. Risk no more than 1% of the account per trade.
3. Never risk money you cannot lose.
4. One strategy. One market. One timeframe. Until it is boring.
5. Journal every trade.
6. Stop trading after 3 losses in a day.
7. No trading on news you do not understand.

## Live trading

Paper mode is the default. Live order placement is opt-in: set `LIVE_TRADING_ENABLED=true`,
`EXCHANGE`, `API_KEY` and `API_SECRET` (and `TESTNET=true` for testnet). The bot then uses
`live.py` (Bybit by default) to place market entries with stop loss and take profit on the
chosen exchange through your proxy. The kill switch and daily, weekly and monthly loss limits
stay active. Read `live.py` and its safety checklist before you enable it.

## Disclaimer

This software is education, not financial advice. Markets can take all your money.
Past results do not predict future results. You are responsible for your own trades.
Test everything in paper mode first. The author is not liable for any loss.
