#!/usr/bin/env python3
"""Risk of ruin calculator (Module 12)."""
from __future__ import annotations

import argparse
import math


def losing_streak_prob(win_rate, streak):
    return (1 - win_rate) ** streak


def kelly(win_rate, avg_win, avg_loss):
    if avg_win <= 0:
        return 0.0
    return (win_rate * avg_win - (1 - win_rate) * avg_loss) / avg_win


def recovery_gain(drawdown):
    if drawdown >= 1:
        return float("inf")
    return 1.0 / (1.0 - drawdown) - 1.0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Risk of ruin calculator (Module 12).")
    ap.add_argument("--win-rate", type=float, required=True)
    ap.add_argument("--avg-win", type=float, required=True)
    ap.add_argument("--avg-loss", type=float, default=1.0)
    ap.add_argument("--risk", type=float, default=0.01)
    ap.add_argument("--trades", type=int, default=100)
    args = ap.parse_args(argv)
    wr = args.win_rate
    aw = args.avg_win
    al = args.avg_loss
    risk = args.risk
    print("=== Risk of ruin (Module 12) ===")
    print(f"Win rate: {wr:.1%}   Avg win: {aw:.2f}R   Avg loss: {al:.2f}R   Risk per trade: {risk:.2%}")
    print()
    print("Losing streak probabilities:")
    for s in (3, 5, 7, 10):
        print(f"  {s} losses in a row: {losing_streak_prob(wr, s):.2%}")
    print()
    print("Drawdown after consecutive losses (at the chosen risk):")
    for s in (5, 10, 20):
        dd = s * risk
        print(f"  {s} losses: {dd:.1%} drawdown, needs {recovery_gain(dd):.1%} gain to recover")
    k = kelly(wr, aw, al)
    print()
    print(f"Kelly %: {k:.2%}  (half Kelly {k/2:.2%}, quarter Kelly {k/4:.2%})")
    print("Practical rule: use 1% or less. Kelly assumes a known, stable edge.")
    print()
    print("Survival rules:")
    print("  - Risk 1% or less per trade.")
    print("  - Stop at 3R daily loss. Stop at 6R weekly loss. Stop at 10R monthly loss.")
    print("  - Never trade without a stop loss.")
    print("  - Never add to a losing trade.")
    print("  - Keep risk capital separate from living money.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
