import argparse
import csv
import math
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bot
import backtest
import risk_of_ruin


def make_rows(n=80, trend="up"):
    rows = []
    price = 100.0
    for i in range(n):
        if trend == "up":
            drift = 0.3 if i % 7 != 0 else -1.2
        elif trend == "range":
            drift = 0.05 * (1 if i % 2 == 0 else -1)
        else:
            drift = -0.3
        o = price
        c = price + drift
        h = max(o, c) + 0.4
        l = min(o, c) - 0.4
        rows.append({"ts": i * 3600_000, "open": o, "high": h, "low": l,
                     "close": c, "volume": 1000.0 + (i % 5) * 200})
        price = c
    return rows


def make_trend_signal_rows():
    rows = []
    price = 100.0
    for i in range(100):
        o = price
        c = price + 0.18
        rows.append({"ts": i * 3600_000, "open": o, "high": max(o, c) + 0.08,
                     "low": min(o, c) - 0.08, "close": c, "volume": 1000.0})
        price = c
    p = price
    for _ in range(4):
        o = p
        c = p - 0.25
        rows.append({"ts": len(rows) * 3600_000, "open": o, "high": max(o, c) + 0.08,
                     "low": min(o, c) - 0.08, "close": c, "volume": 1000.0})
        p = c
    prev = rows[-1]
    lvl = prev["high"]
    rows.append({"ts": len(rows) * 3600_000, "open": prev["close"] - 0.02,
                 "high": lvl + 0.3, "low": prev["close"] - 0.05,
                 "close": lvl + 0.25, "volume": 2500.0})
    return rows


def make_range_signal_rows():
    rows = []
    p = 100.0
    for i in range(120):
        target = 100.0 + 0.4 * math.sin(i * 2 * math.pi / 20)
        o, c = p, target
        rows.append({"ts": i * 3600_000, "open": o, "high": max(o, c) + 0.03,
                     "low": min(o, c) - 0.03, "close": c, "volume": 1000.0})
        p = c
    for _ in range(19):
        o, c = p, p - 0.06
        rows.append({"ts": len(rows) * 3600_000, "open": o, "high": max(o, c) + 0.03,
                     "low": min(o, c) - 0.03, "close": c, "volume": 1000.0})
        p = c
    prev = rows[-1]
    lvl = prev["high"]
    rows.append({"ts": len(rows) * 3600_000, "open": prev["close"] - 0.02,
                 "high": lvl + 0.1, "low": prev["close"] - 0.05,
                 "close": lvl + 0.08, "volume": 500.0})
    return rows


def make_htf_rows(kind):
    rows = []
    p = 100.0
    for i in range(120):
        if kind == "flat":
            target = 100.0 + 0.2 * math.sin((i + 2) * 2 * math.pi / 20)
        elif kind == "up":
            target = p + 0.2
        else:
            target = p - 0.2
        o, c = p, target
        rows.append({"ts": i * 14400_000, "open": o, "high": max(o, c) + 0.05,
                     "low": min(o, c) - 0.05, "close": c, "volume": 1000.0})
        p = c
    return rows


def run_auto_cycle(base_rows, htf_rows, strategy="auto"):
    orig = bot.fetch_candles
    def fake(source, symbol, timeframe, limit, csv, market=""):
        return htf_rows if timeframe == "4h" else base_rows
    bot.fetch_candles = fake
    try:
        with tempfile.TemporaryDirectory() as d:
            args = argparse.Namespace(
                market="crypto", symbol="BTC/USDT", timeframe="1h", limit=200,
                balance=1000.0, source="auto", csv="", htf_csv="", htf_timeframe="4h",
                no_htf=False, expiry=1, payout=0.85, strategy=strategy,
                state=str(Path(d) / "state.json"), log=str(Path(d) / "log.csv"),
            )
            b = bot.Bot(args)
            b.cycle()
            log_text = Path(args.log).read_text(encoding="utf-8") if Path(args.log).exists() else ""
            return dict(b.state), log_text
    finally:
        bot.fetch_candles = orig


def test_auto_htf_trend_data_opens():
    state, _ = run_auto_cycle(make_trend_signal_rows(), make_htf_rows("up"))
    pos = state.get("position")
    assert pos is not None, state.get("last_signal")
    assert pos["side"] == "long"
    assert pos["signal_strategy"] == "trend_pullback"
    assert "aligned" in state["last_signal"]


def test_auto_htf_range_data_opens():
    state, _ = run_auto_cycle(make_range_signal_rows(), make_htf_rows("flat"))
    pos = state.get("position")
    assert pos is not None, state.get("last_signal")
    assert pos["side"] == "long"
    assert pos["signal_strategy"] == "mean_reversion"
    assert "aligned" in state["last_signal"]


def test_auto_htf_relaxes_instead_of_blocking():
    state, _ = run_auto_cycle(make_range_signal_rows(), make_htf_rows("down"))
    pos = state.get("position")
    assert pos is not None, state.get("last_signal")
    assert pos["signal_strategy"] == "mean_reversion"
    assert "filter relaxed" in state["last_signal"]


def test_fixed_strategy_still_blocked_by_htf():
    state, log_text = run_auto_cycle(make_range_signal_rows(), make_htf_rows("up"),
                                     strategy="mean_reversion")
    assert state.get("position") is None
    assert "skip" in log_text


def test_indicators_no_crash():
    rows = bot.with_indicators(make_rows(80))
    assert len(rows) == 80
    for r in rows:
        for k in ("ema20", "ema50", "rsi14", "bb_lo", "box_hi", "atr14"):
            assert k in r


def test_signal_functions_return_tuple():
    rows = bot.with_indicators(make_rows(80))
    for name in bot.STRATEGIES:
        ok, reason = bot.signal_for(name, rows)
        assert isinstance(ok, bool)
        assert isinstance(reason, str) and len(reason) > 0


def test_position_size():
    q = bot.position_size(1000.0, 50.0)
    assert q > 0
    assert q <= 1000.0 / 50.0
    assert bot.position_size(0, 50) == 0.0
    assert bot.position_size(1000, 0) == 0.0


def test_trend_pullback_needs_50():
    rows = bot.with_indicators(make_rows(30))
    ok, reason = bot.trend_pullback(rows)
    assert ok is False
    assert "not enough" in reason


def test_backtest_runs():
    rows = make_rows(200)
    res = backtest.run_strategy(rows, "trend_pullback")
    assert set(res.keys()) >= {"strategy", "trades", "win_rate", "expectancy_r",
                                "profit_factor", "max_drawdown_r", "sharpe"}
    assert res["strategy"] == "trend_pullback"


def test_backtest_all_strategies():
    rows = make_rows(200)
    for s in bot.STRATEGIES:
        res = backtest.run_strategy(rows, s)
        assert res["strategy"] == s
        assert isinstance(res["trades"], int)


def test_htf_direction():
    rows = bot.with_indicators(make_rows(80))
    direction, reason = bot.htf_direction(rows)
    assert direction in ("up", "down", "flat")
    assert isinstance(reason, str) and len(reason) > 0


def test_htf_allows_never_against():
    # long strategies must not trade against a down higher timeframe
    ok, _ = bot.htf_allows("trend_pullback", "down")
    assert ok is False
    ok, _ = bot.htf_allows("trend_pullback", "up")
    assert ok is True


def test_risk_of_ruin_kelly():
    k = risk_of_ruin.kelly(0.4, 2.5, 1.0)
    assert 0.15 < k < 0.17


def test_risk_of_ruin_streak():
    p = risk_of_ruin.losing_streak_prob(0.4, 3)
    assert 0.21 < p < 0.22


def test_risk_of_ruin_recovery():
    g = risk_of_ruin.recovery_gain(0.5)
    assert abs(g - 1.0) < 1e-9


def test_backtest_htf_filter():
    rows = make_rows(200)
    htf = make_rows(60, trend="up")
    res = backtest.run_strategy(rows, "trend_pullback", htf)
    assert isinstance(res["trades"], int)


def test_yahoo_symbol_mapping():
    assert bot.yahoo_symbol("EUR/USD") == "EURUSD=X"
    assert bot.yahoo_symbol("BTC/USDT") == "BTC-USD"
    assert bot.yahoo_symbol("XAU/USD") == "GC=F"


def test_directional_signals_all_strategies():
    rows = bot.with_indicators(make_rows(120, trend="down"))
    for name in bot.STRATEGIES:
        side, why = bot.direction_for(name, rows)
        assert side in (None, "long", "short")
        assert isinstance(why, str) and why
    side, why, used = bot.signal_details("auto", rows)
    assert side in (None, "long", "short")
    assert used in bot.STRATEGIES


def test_binary_open_and_settle():
    with tempfile.TemporaryDirectory() as d:
        args = argparse.Namespace(
            market="binary", symbol="EUR/USD", timeframe="1m", limit=50,
            balance=1000.0, source="auto", csv="", htf_csv="", htf_timeframe="",
            no_htf=True, expiry=1, payout=0.85, strategy="auto",
            state=str(Path(d) / "state.json"), log=str(Path(d) / "log.csv"),
        )
        b = bot.Bot(args)
        cfg = b.set_config({"market": "binary", "symbol": "EUR/USD", "expiry": 2, "payout": 0.8})
        assert cfg["market"] == "binary" and cfg["expiry"] == 2
        c = b.open_binary("higher", price=1.1000, stake=10, settle_ts=1000)
        assert c["side"] == "higher" and c["stake"] == 10
        assert abs(b.state["balance"] - 990.0) < 1e-6
        res = b._settle_binary_locked(1.1010, "test")
        assert res["result"] == "win"
        assert abs(b.state["balance"] - 1008.0) < 1e-6
        assert b.state["binary_wins"] == 1


def test_config_switch_market():
    with tempfile.TemporaryDirectory() as d:
        args = argparse.Namespace(
            market="crypto", symbol="BTC/USDT", timeframe="1h", limit=50,
            balance=1000.0, source="auto", csv="", htf_csv="", htf_timeframe="",
            no_htf=True, expiry=1, payout=0.85, strategy="trend_pullback",
            state=str(Path(d) / "state.json"), log=str(Path(d) / "log.csv"),
        )
        b = bot.Bot(args)
        cfg = b.set_config({"market": "forex", "symbol": "", "timeframe": "5m", "strategy": "auto"})
        assert cfg["market"] == "forex"
        assert cfg["symbol"] == "EUR/USD"
        assert cfg["timeframe"] == "5m"
        assert cfg["strategy"] == "auto"


def make_bot(d, market="crypto", symbol="BTC/USDT", **kw):
    args = argparse.Namespace(
        market=market, symbol=symbol, timeframe="1h", limit=120,
        balance=1000.0, source="auto", csv="", htf_csv="", htf_timeframe="",
        no_htf=True, expiry=1, payout=0.85, strategy="auto",
        state=str(Path(d) / "state.json"), log=str(Path(d) / "log.csv"),
    )
    for k, v in kw.items():
        setattr(args, k, v)
    return bot.Bot(args)


def test_demand_for_trend():
    rows = bot.with_indicators(make_rows(80))
    d = bot.demand_for(rows)
    assert set(d) >= {"score", "label", "buy_pressure", "volume_ratio", "momentum_pct"}
    assert 0 <= d["score"] <= 100
    assert d["buy_pressure"] > 50
    empty = bot.demand_for([])
    assert empty["score"] == 50


def test_setup_score_confluence():
    rows = bot.with_indicators(make_trend_signal_rows())
    good = {"score": 80, "label": "strong demand", "buy_pressure": 70.0,
            "volume_ratio": 1.6, "momentum_pct": 1.0}
    bad = {"score": 20, "label": "strong supply", "buy_pressure": 30.0,
           "volume_ratio": 0.5, "momentum_pct": -1.0}
    high = bot.setup_score("trend_pullback", "long", rows, "up", good)
    low = bot.setup_score("trend_pullback", "long", rows, "down", bad)
    assert 0 <= low < high <= 100
    assert bot.grade_for(high) in ("A", "B", "C", "D")
    assert bot.setup_score("trend_pullback", None, rows, "up", good) == 0


def test_live_status_position_and_binary():
    fake = {"price": 101.0, "change_pct": 1.0, "high": 102.0, "low": 99.0,
            "volume": 10.0, "bid": 100.9, "ask": 101.1, "source": "Test", "time": 1}
    orig = bot.live_quote
    bot.live_quote = lambda *a, **k: dict(fake)
    try:
        with tempfile.TemporaryDirectory() as d:
            b = make_bot(d)
            b.open_trade("long", price=100.0, stop=98.0, target=104.0, qty=1.0)
            live = b.live_status(force=True)
            assert live["quote"]["price"] == 101.0
            assert abs(live["position"]["pnl"] - 1.0) < 1e-6
            assert abs(live["position"]["r"] - 0.5) < 1e-6
        with tempfile.TemporaryDirectory() as d:
            b = make_bot(d, market="binary", symbol="EUR/USD")
            settle = int(__import__("time").time() * 1000) + 60000
            b.open_binary("higher", price=1.1000, stake=10, settle_ts=settle)
            bot.live_quote = lambda *a, **k: {**fake, "price": 1.1010}
            live = b.live_status(force=True)
            c = live["binary_contract"]
            assert c["outcome"] == "higher" and c["winning"] is True
            assert c["seconds_left"] > 0
    finally:
        bot.live_quote = orig


def test_realtime_tick_closes_stop():
    fake = {"price": 97.5, "change_pct": -2.0, "high": 100.0, "low": 97.0,
            "volume": 1.0, "bid": 97.4, "ask": 97.6, "source": "Test", "time": 1}
    orig = bot.live_quote
    bot.live_quote = lambda *a, **k: dict(fake)
    try:
        with tempfile.TemporaryDirectory() as d:
            b = make_bot(d)
            b.open_trade("long", price=100.0, stop=98.0, target=104.0, qty=1.0)
            live = b.realtime_tick()
            assert b.state.get("position") is None
            assert live.get("closed", {}).get("kind") == "stop"
    finally:
        bot.live_quote = orig


def test_realtime_tick_settles_binary():
    fake = {"price": 1.1010, "change_pct": 0.1, "high": 1.1020, "low": 1.0990,
            "volume": 1.0, "bid": 1.1009, "ask": 1.1011, "source": "Test", "time": 1}
    orig = bot.live_quote
    bot.live_quote = lambda *a, **k: dict(fake)
    try:
        with tempfile.TemporaryDirectory() as d:
            b = make_bot(d, market="binary", symbol="EUR/USD")
            b.open_binary("higher", price=1.1000, stake=10, settle_ts=1000)
            live = b.realtime_tick()
            assert b.state.get("binary_contract") is None
            assert live.get("settled", {}).get("result") == "win"
    finally:
        bot.live_quote = orig


def test_scan_market_ranks():
    orig = bot.fetch_candles
    bot.fetch_candles = lambda source, symbol, timeframe, limit, csv, market="": make_trend_signal_rows()
    try:
        with tempfile.TemporaryDirectory() as d:
            b = make_bot(d, market="crypto")
            res = b.scan_market()
            assert len(res["items"]) == len(bot.MARKET_SYMBOLS["crypto"])
            assert res["items"][0]["side"] == "long"
            scores = [it["score"] for it in res["items"] if it["side"] != "none"]
            assert scores == sorted(scores, reverse=True)
            assert "demand" in res["items"][0]
    finally:
        bot.fetch_candles = orig


def test_scan_signals_scored():
    orig = bot.fetch_candles
    bot.fetch_candles = lambda source, symbol, timeframe, limit, csv, market="": make_trend_signal_rows()
    try:
        with tempfile.TemporaryDirectory() as d:
            b = make_bot(d)
            res = b.scan_signals()
            assert "demand" in res and "htf" in res
            assert len(res["signals"]) == len(bot.STRATEGIES)
            for s in res["signals"]:
                assert "score" in s and "grade" in s
            assert "score" in res["best"] and "grade" in res["best"]
    finally:
        bot.fetch_candles = orig


def test_coinbase_gold_proxy_and_resample():
    import time as _time
    now_s = int(_time.time())
    base = (now_s // 3600) * 3600 - 8 * 3600
    raw = [[base - 3600 * i, 100.0 + i, 101.0 + i, 99.0 + i, 100.5 + i, 1.0] for i in range(10)]
    seen = {}

    def fake_http_json(url, timeout=20, headers=None):
        seen["url"] = url
        return raw

    orig = bot.http_json
    bot.http_json = fake_http_json
    try:
        rows = bot.fetch_coinbase("XAU/USD", "1h", 5)
        assert "PAXG-USD" in seen["url"]
        assert rows
        rows2 = bot.fetch_coinbase("BTC/USDT", "4h", 50)
        assert "granularity=3600" in seen["url"]
        assert rows2
        assert all(r["high"] >= r["open"] and r["low"] <= r["close"] for r in rows2)
    finally:
        bot.http_json = orig


def test_fetch_candles_gold_proxy_and_daily_only_fallback():
    rows = make_rows(60)
    orig_yahoo, orig_cb, orig_http = bot.fetch_yahoo, bot.fetch_coinbase, bot.http_json

    def bad_yahoo(*a, **k):
        raise RuntimeError("Yahoo: HTTP Error 429")

    bot.fetch_yahoo = bad_yahoo
    bot.fetch_coinbase = lambda symbol, timeframe, limit: rows
    bot.http_json = lambda url, timeout=20, headers=None: {
        "rates": {"2026-12-30": {"USD": 1.05}, "2026-12-31": {"USD": 1.06}}
    }
    try:
        got = bot.fetch_candles("auto", "XAU/USD", "1h", 50, "", "forex")
        assert got == rows
        assert "PAXG" in bot.candle_feed("XAU/USD")
        bot.fetch_coinbase = lambda *a, **k: []
        try:
            bot.fetch_candles("auto", "EUR/USD", "1h", 50, "", "forex")
            raise AssertionError("intraday forex should not use daily candles")
        except RuntimeError as exc:
            assert "1d" in str(exc)
        daily = bot.fetch_candles("auto", "EUR/USD", "1d", 50, "", "forex")
        assert len(daily) == 2
        assert daily[0]["open"] == 1.05 and daily[0]["close"] == 1.05
        assert daily[1]["open"] == 1.05 and daily[1]["high"] == 1.06
        assert daily[1]["low"] == 1.05 and daily[1]["close"] == 1.06
    finally:
        bot.fetch_yahoo, bot.fetch_coinbase, bot.http_json = orig_yahoo, orig_cb, orig_http


def test_swissquote_quote_mid_and_spread():
    payload = [{"ts": 1798720948713, "spreadProfilePrices": [
        {"spreadProfile": "elite", "bid": 1.0, "ask": 1.2},
        {"spreadProfile": "premium", "bid": 1.0599, "ask": 1.0601},
    ]}]
    orig_http = bot.http_json
    orig_cache = dict(bot._CHANGE_CACHE)
    bot.http_json = lambda url, timeout=20, headers=None: (
        payload if "swissquote" in url else {"open": "100.0"})
    try:
        q = bot.fetch_swissquote_quote("EUR/USD")
        assert q["source"] == "Swissquote"
        assert abs(q["price"] - 1.06) < 1e-9
        assert q["bid"] == 1.0599 and q["ask"] == 1.0601
        assert q["change_pct"] == 0.0
        g = bot.fetch_swissquote_quote("XAU/USD")
        assert g["source"] == "Swissquote" and g["bid"] == 1.0599
    finally:
        bot.http_json = orig_http
        bot._CHANGE_CACHE.clear()
        bot._CHANGE_CACHE.update(orig_cache)


if __name__ == "__main__":
    import traceback
    tests = [test_indicators_no_crash, test_signal_functions_return_tuple,
             test_position_size, test_trend_pullback_needs_50, test_backtest_runs,
             test_backtest_all_strategies, test_htf_direction, test_htf_allows_never_against,
             test_risk_of_ruin_kelly, test_risk_of_ruin_streak, test_risk_of_ruin_recovery,
             test_backtest_htf_filter, test_yahoo_symbol_mapping,
             test_directional_signals_all_strategies, test_binary_open_and_settle,
             test_config_switch_market, test_auto_htf_trend_data_opens,
             test_auto_htf_range_data_opens, test_auto_htf_relaxes_instead_of_blocking,
             test_fixed_strategy_still_blocked_by_htf, test_demand_for_trend,
             test_setup_score_confluence, test_live_status_position_and_binary,
             test_realtime_tick_closes_stop, test_realtime_tick_settles_binary,
             test_scan_market_ranks, test_scan_signals_scored,
             test_coinbase_gold_proxy_and_resample,
             test_fetch_candles_gold_proxy_and_daily_only_fallback,
             test_swissquote_quote_mid_and_spread]
    failed = 0
    for t in tests:
        try:
            t()
            print(f"PASS {t.__name__}")
        except Exception as e:
            failed += 1
            print(f"FAIL {t.__name__}: {e}")
            traceback.print_exc()
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    raise SystemExit(1 if failed else 0)
