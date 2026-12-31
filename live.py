#!/usr/bin/env python3
"""Live trading helper (opt-in).

This module is NOT used by bot.py unless LIVE_TRADING_ENABLED=true.
It places real orders on an exchange through ccxt. Default is testnet.

Safety rules:
  - Paper trade first. Real money only after 30 paper trades with positive expectancy.
  - Withdrawal permission: OFF on API keys.
  - IP whitelist: ON.
  - Use a testnet before mainnet.
  - Never store API keys in code. Use environment variables.
"""
from __future__ import annotations

import os
import time
from typing import Any

try:
    import ccxt  # type: ignore
except ImportError:
    ccxt = None


def _proxy() -> str | None:
    for key in ("PROXY_URL", "HTTPS_PROXY", "https_proxy", "HTTP_PROXY",
                "http_proxy", "ALL_PROXY", "all_proxy"):
        v = os.getenv(key)
        if v:
            return v
    return None


class LiveExecutor:
    """Thin wrapper around ccxt for entries, stops and take profits."""

    def __init__(self, exchange_id: str, api_key: str, api_secret: str,
                 testnet: bool = True, symbol: str = "BTC/USDT",
                 proxy: str | None = None):
        if ccxt is None:
            raise RuntimeError("ccxt is not installed. pip install ccxt")
        if os.getenv("LIVE_TRADING_ENABLED") != "true":
            raise RuntimeError("Live trading is locked. Set LIVE_TRADING_ENABLED=true")
        klass = getattr(ccxt, exchange_id, None)
        if klass is None:
            raise RuntimeError(f"Unknown exchange: {exchange_id}")
        cfg: dict[str, Any] = {"apiKey": api_key, "secret": api_secret,
                               "enableRateLimit": True}
        p = proxy or _proxy()
        if p:
            cfg["proxies"] = {"http": p, "https": p}
        self.ex = klass(cfg)
        self.testnet = testnet
        if testnet and hasattr(self.ex, "set_sandbox_mode"):
            self.ex.set_sandbox_mode(True)
        self.symbol = symbol
        self.exchange_id = exchange_id

    def fetch_balance(self) -> float:
        bal = self.ex.fetch_balance()
        # prefer USDT, then quote currency
        for key in ("USDT", "USD", "USDC"):
            if key in bal.get("total", {}):
                return float(bal["total"][key])
        # fallback: first total
        totals = bal.get("total", {})
        if totals:
            return float(list(totals.values())[0])
        return 0.0

    def place_market_buy(self, qty: float) -> Any:
        return self.ex.create_market_buy_order(self.symbol, qty)

    def place_market_sell(self, qty: float) -> Any:
        return self.ex.create_market_sell_order(self.symbol, qty)

    def place_stop_loss(self, stop_price: float, qty: float) -> Any:
        # Bybit/derivatives use stop orders; spot uses stop_loss
        try:
            return self.ex.create_order(self.symbol, "stop_loss", "sell", qty, None,
                                       {"stopPrice": stop_price})
        except Exception:
            return self.ex.create_order(self.symbol, "stop", "sell", qty, None,
                                       {"stopPrice": stop_price})

    def place_take_profit(self, target_price: float, qty: float) -> Any:
        return self.ex.create_limit_sell_order(self.symbol, qty, target_price)

    def cancel_all(self) -> None:
        try:
            open_orders = self.ex.fetch_open_orders(self.symbol)
            for o in open_orders:
                self.ex.cancel_order(o["id"], self.symbol)
        except Exception:
            pass

    def close_position(self, qty: float) -> Any:
        try:
            return self.ex.create_market_sell_order(self.symbol, qty)
        except Exception:
            return self.ex.create_market_buy_order(self.symbol, qty)

    def fetch_positions(self) -> list:
        try:
            return self.ex.fetch_positions([self.symbol])
        except Exception:
            return []

    def fetch_ticker_price(self) -> float | None:
        try:
            t = self.ex.fetch_ticker(self.symbol)
            return float(t.get("last") or t.get("close"))
        except Exception:
            return None


def safety_checklist() -> str:
    return (
        "Before you turn on live trading:\n"
        "  1. 30 paper trades with positive expectancy.\n"
        "  2. API key with withdrawal permission OFF and IP whitelist ON.\n"
        "  3. Test on a testnet for at least one week.\n"
        "  4. Daily loss limit (3R), weekly (6R), monthly (10R) coded and tested.\n"
        "  5. Kill switch tested: closes all positions and stops the loop.\n"
        "  6. You accept that this code can lose real money.\n"
    )
