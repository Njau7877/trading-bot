#!/usr/bin/env python3
"""Append one trade to trade_journal.csv (Module 06 journal)."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
JOURNAL = HERE / "trade_journal.csv"
FIELDS = ["date_time", "pair_timeframe", "strategy", "market_state", "entry", "stop",
          "target", "size", "risk", "result_r", "setup_screenshot", "what_went_well",
          "what_went_wrong", "mistake_tag"]


def main():
    ap = argparse.ArgumentParser(description="Append one trade to trade_journal.csv")
    ap.add_argument("--date-time", default=datetime.now().strftime("%Y-%m-%d %H:%M EAT"))
    ap.add_argument("--pair", default="BTC/USDT 1H")
    ap.add_argument("--strategy", default="Trend pullback")
    ap.add_argument("--market-state", default="")
    ap.add_argument("--entry", default="")
    ap.add_argument("--stop", default="")
    ap.add_argument("--target", default="")
    ap.add_argument("--size", default="")
    ap.add_argument("--risk", default="")
    ap.add_argument("--result", default="")
    ap.add_argument("--screenshot", default="")
    ap.add_argument("--well", default="")
    ap.add_argument("--wrong", default="")
    ap.add_argument("--tag", default="none")
    args = ap.parse_args()
    row = {
        "date_time": args.date_time, "pair_timeframe": args.pair, "strategy": args.strategy,
        "market_state": args.market_state, "entry": args.entry, "stop": args.stop,
        "target": args.target, "size": args.size, "risk": args.risk, "result_r": args.result,
        "setup_screenshot": args.screenshot, "what_went_well": args.well,
        "what_went_wrong": args.wrong, "mistake_tag": args.tag,
    }
    new = not JOURNAL.exists() or JOURNAL.stat().st_size == 0
    with JOURNAL.open("a", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        if new:
            w.writeheader()
        w.writerow(row)
    print(f"Appended trade to {JOURNAL}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
