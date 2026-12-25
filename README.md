# Trading Bot (Paper Mode)

A paper trading bot built on the Top 1% Trader Course. It reads public candles, runs
four strategy playbooks, manages a paper position, and stops itself on risk limits.

It does not place real orders. It does not promise profit. Paper results are not
proof of future results.

## What it does

- Four strategies from Module 03: trend pullback, range breakout, breakout retest, mean reversion.
- Multi-timeframe filter (Module 09): the higher timeframe sets direction. Never trade against it.
- Position management (Module 10): partial profit at 1R, stop to breakeven, trailing stop under the 20 EMA.
- Risk guards (Module 12): daily (3R), weekly (6R) and monthly (10R) loss limits, plus runaway-order and API-error guards.
- Backtester with fees, stop, target, partials and higher-timeframe filter.
- Risk of ruin calculator: losing streak odds, drawdown, recovery math, Kelly.
- Trade journal (Module 06 template).
- Live trading skeleton in live.py (locked by default, testnet first).

## Quick start

```
python3 bot.py --once
python3 bot.py --once --strategy range_breakout
python3 bot.py --loop --interval 60
python3 bot.py --once --csv btc_1h.csv
python3 bot.py --once --csv btc_1h.csv --htf-csv btc_4h.csv
python3 backtest.py --csv btc_1h.csv --all
python3 risk_of_ruin.py --win-rate 0.4 --avg-win 2.5 --avg-loss 1.0
```

No install and no API keys are needed for paper mode. The bot reads public Binance
klines, then falls back to public Coinbase candles. ccxt is optional.

## Files

- bot.py - the bot.
- backtest.py - backtest on a CSV.
- risk_of_ruin.py - risk of ruin calculator.
- journal.py - append one trade to trade_journal.csv.
- live.py - live trading skeleton (locked).
- test_bot.py - tests. Run with python3 test_bot.py.
- paper_state.json - created on first run.
- bot_log.csv - one row per event.
- trade_journal.csv - one row per trade.

## Safety rules

1. Paper trade first. Real money only after 30 paper trades with positive expectancy.
2. Risk no more than 1% of the account per trade.
3. Never risk money you cannot lose.
4. One strategy. One market. One timeframe. Until it is boring.
5. Journal every trade.
6. Stop trading after 3 losses in a day.
7. No trading on news you do not understand.

## Live trading

Live order placement is not enabled. PAPER = True is fixed in bot.py. The live
branch stops the bot. live.py holds the skeleton (limit entry, stop loss, take
profit, fill checker, cancel all). To use it you must set LIVE_TRADING_ENABLED=true
in .env, use a testnet first, and pass --i-understand-live-risk. Read live.py
before you touch it.

## Disclaimer

This software is education, not financial advice. Markets can take all your money.
Past results do not predict future results. You are responsible for your own trades.
Test everything in paper mode first. The author is not liable for any loss.
