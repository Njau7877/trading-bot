#!/usr/bin/env python3
"""Live trading skeleton (LOCKED)."""
from __future__ import annotations

import os
from typing import Any

try:
    import ccxt
except ImportError:
    ccxt = None


class LiveExecutor:
    def __init__(self, exchange_id, api_key, api_secret, testnet=True, symbol="BTC/USDT"):
        if ccxt is None:
            raise RuntimeError("ccxt is not installed")
        if os.getenv("LIVE_TRADING_ENABLED") != "true":
            raise RuntimeError("Live trading is locked. Set LIVE_TRADING_ENABLED=true")
        klass = getattr(ccxt, exchange_id, None)
        if klass is None:
            raise RuntimeError(f"Unknown exchange: {exchange_id}")
        self.ex = klass({"apiKey": api_key, "secret": api_secret, "enableRateLimit": True})
        if testnet and hasattr(self.ex, "set_sandbox_mode"):
            self.ex.set_sandbox_mode(True)
        self.symbol = symbol
        self.testnet = testnet

    def place_limit_buy(self, price, qty):
        return self.ex.create_limit_buy_order(self.symbol, qty, price)

    def place_stop_loss(self, stop_price, qty):
        return self.ex.create_order(self.symbol, "stop_loss", "sell", qty, None, {"stopPrice": stop_price})

    def place_take_profit(self, target_price, qty):
        return self.ex.create_limit_sell_order(self.symbol, qty, target_price)

    def check_fills(self, order_id):
        return self.ex.fetch_order(order_id, self.symbol)

    def cancel_all(self):
        for o in self.ex.fetch_open_orders(self.symbol):
            self.ex.cancel_order(o["id"], self.symbol)

    def close_position(self, qty):
        return self.ex.create_market_sell_order(self.symbol, qty)


def safety_checklist():
    return ("Before you turn on live trading:\n"
            "  1. 30 paper trades with positive expectancy.\n"
            "  2. API key with withdrawal permission OFF and IP whitelist ON.\n"
            "  3. Test on a testnet for at least one week.\n"
            "  4. Daily (3R), weekly (6R), monthly (10R) loss limits coded and tested.\n"
            "  5. Kill switch tested.\n"
            "  6. You accept that this code can lose real money.\n")
