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


if __name__ == "__main__":
    import traceback
    tests = [test_indicators_no_crash, test_signal_functions_return_tuple,
             test_position_size, test_trend_pullback_needs_50, test_backtest_runs,
             test_backtest_all_strategies, test_htf_direction, test_htf_allows_never_against,
             test_risk_of_ruin_kelly, test_risk_of_ruin_streak, test_risk_of_ruin_recovery,
             test_backtest_htf_filter]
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
