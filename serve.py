#!/usr/bin/env python3
"""Web entry point for Render (and other hosts that need an HTTP port).

Runs the paper bot in a background thread and serves a small health page on $PORT.
The bot itself never places real orders (PAPER = True is fixed in bot.py).
"""
from __future__ import annotations

import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import bot


def run_bot():
    import argparse
    args = argparse.Namespace(
        symbol=os.getenv("SYMBOL", "BTC/USDT"),
        timeframe=os.getenv("TIMEFRAME", "1h"),
        limit=200,
        balance=float(os.getenv("BALANCE", "1000")),
        source="auto",
        csv="",
        htf_csv="",
        htf_timeframe="",
        no_htf=True,
        state="/tmp/paper_state.json",
        log="/tmp/bot_log.csv",
        strategy=os.getenv("STRATEGY", "trend_pullback"),
        once=False,
        loop=True,
        interval=60,
    )
    args.limit = max(50, min(args.limit, 1000))
    args.interval = max(10, args.interval)
    b = bot.Bot(args)
    b.run()


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(b"trading bot (paper mode) is running\n")

    def log_message(self, *a):
        pass


def main():
    threading.Thread(target=run_bot, daemon=True).start()
    port = int(os.getenv("PORT", "10000"))
    httpd = HTTPServer(("0.0.0.0", port), Handler)
    print(f"Listening on {port}")
    httpd.serve_forever()


if __name__ == "__main__":
    main()
