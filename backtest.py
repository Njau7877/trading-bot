#!/usr/bin/env python3
"""Backtest all four playbooks from Module 03 on a CSV of candles."""
from __future__ import annotations

import argparse
import csv
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bot

FEE = bot.FEE
STOP = bot.STOP_PCT
STRATEGIES = bot.STRATEGIES


def load_csv(path):
    return bot.fetch_csv(Path(path))


def run_strategy(rows, strategy, htf_rows=None):
    rows = bot.with_indicators(rows)
    if htf_rows:
        htf_rows = bot.with_indicators(htf_rows)
    trades_r = []
    position = None
    for i in range(60, len(rows)):
        row = rows[i]
        htf_ok = True
        if htf_rows is not None:
            htf_idx = None
            for j in range(len(htf_rows)):
                if htf_rows[j]["ts"] <= row["ts"]:
                    htf_idx = j
                else:
                    break
            if htf_idx is not None and htf_idx >= 50:
                direction, _ = bot.htf_direction(htf_rows[:htf_idx + 1])
                htf_ok, _ = bot.htf_allows(strategy, direction)
        if position is None:
            if htf_ok:
                ok, _ = bot.signal_for(strategy, rows[:i + 1])
                if ok:
                    entry = row["close"]
                    stop = entry * (1 - bot.STOP_PCT)
                    target = entry * (1 + 2 * bot.STOP_PCT)
                    position = {"entry": entry, "stop": stop, "target": target,
                                "partial_done": False}
        else:
            entry = position["entry"]
            stop = position["stop"]
            target = position["target"]
            risk_per_unit = entry - stop if entry > stop else entry * bot.STOP_PCT
            if (not position["partial_done"] and row["high"] >= entry + (entry - stop)):
                r_part = ((entry + (entry - stop)) - entry) / (entry - stop) - 2 * bot.FEE / bot.STOP_PCT
                trades_r.append(r_part * 0.5)
                position["partial_done"] = True
                position["stop"] = entry
                stop = entry
            if row["low"] <= stop:
                r = (stop - entry) / entry / bot.STOP_PCT - 2 * bot.FEE / bot.STOP_PCT
                trades_r.append(r * (0.5 if position["partial_done"] else 1.0))
                position = None
                continue
            if row["high"] >= target:
                r = (target - entry) / entry / bot.STOP_PCT - 2 * bot.FEE / bot.STOP_PCT
                trades_r.append(r * (0.5 if position["partial_done"] else 1.0))
                position = None
                continue
            if position["partial_done"]:
                trail = row["ema20"]
                if trail > position["stop"] and trail < row["close"]:
                    position["stop"] = trail
    if position is not None:
        entry = position["entry"]
        last = rows[-1]["close"]
        r = (last - entry) / entry / bot.STOP_PCT - 2 * bot.FEE / bot.STOP_PCT
        weight = 0.5 if position["partial_done"] else 1.0
        trades_r.append(r * weight)
    arr = trades_r
    n = len(arr)
    if n == 0:
        return {"strategy": strategy, "trades": 0, "win_rate": 0.0, "expectancy_r": 0.0,
                "profit_factor": 0.0, "max_drawdown_r": 0.0, "sharpe": 0.0}
    wins = [r for r in arr if r > 0]
    losses = [r for r in arr if r <= 0]
    expectancy = sum(arr) / n
    win_rate = len(wins) / n
    gross_profit = sum(wins)
    gross_loss = abs(sum(losses))
    profit_factor = (gross_profit / gross_loss) if gross_loss > 0 else float("inf")
    equity = 0.0
    peak = 0.0
    max_dd = 0.0
    for r in arr:
        equity += r
        peak = max(peak, equity)
        max_dd = max(max_dd, peak - equity)
    mean = expectancy
    var = sum((r - mean) ** 2 for r in arr) / n
    sd = math.sqrt(var) if var > 0 else 0.0
    sharpe = (mean / sd) if sd > 1e-9 else 0.0
    return {
        "strategy": strategy,
        "trades": n,
        "win_rate": round(win_rate, 3),
        "expectancy_r": round(expectancy, 3),
        "profit_factor": round(profit_factor, 3) if profit_factor != float("inf") else "inf",
        "max_drawdown_r": round(max_dd, 2),
        "sharpe": round(sharpe, 3),
        "avg_win_r": round((sum(wins) / len(wins)) if wins else 0.0, 3),
        "avg_loss_r": round((sum(losses) / len(losses)) if losses else 0.0, 3),
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="Backtest the 4 playbooks on a CSV.")
    ap.add_argument("--csv", required=True)
    ap.add_argument("--htf-csv", default="")
    ap.add_argument("--strategy", default=None, choices=sorted(STRATEGIES))
    ap.add_argument("--all", action="store_true")
    args = ap.parse_args(argv)
    rows = load_csv(args.csv)
    print(f"Loaded {len(rows)} candles from {args.csv}")
    htf_rows = load_csv(args.htf_csv) if args.htf_csv else None
    if htf_rows:
        print(f"Loaded {len(htf_rows)} higher-timeframe candles from {args.htf_csv}")
    targets = list(STRATEGIES) if (args.all or args.strategy is None) else [args.strategy]
    results = []
    for s in targets:
        res = run_strategy(rows, s, htf_rows)
        results.append(res)
        print()
        print(f"=== {s} ===")
        for k, v in res.items():
            if k != "strategy":
                print(f"  {k}: {v}")
    if len(results) > 1:
        print()
        print("=== Summary ===")
        print(f"{'strategy':20}{'trades':>8}{'win%':>8}{'expR':>8}{'PF':>8}{'maxDD':>8}")
        for r in results:
            print(f"{r['strategy']:20}{r['trades']:>8}{r['win_rate']:>8}{r['expectancy_r']:>8}{r['profit_factor']:>8}{r['max_drawdown_r']:>8}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
