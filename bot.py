#!/usr/bin/env python3
"""Trading bot for the Top 1% Trader Course (paper mode).

This is the bot from Module 04, with the advanced modules built in:
  - Multi-timeframe filter (Module 09): higher timeframe sets direction.
  - Position management (Module 10): partial profit, breakeven stop, trailing stop.
  - Risk of ruin guards (Module 12): daily, weekly and monthly R limits.

It does NOT place real orders. PAPER = True is fixed. Live trading is locked.
It does NOT promise profit. Paper results are not proof of future results.

Run:
    python3 bot.py --once
    python3 bot.py --once --strategy range_breakout
    python3 bot.py --loop --interval 60
    python3 bot.py --once --csv btc_1h.csv
    python3 bot.py --once --csv btc_1h.csv --htf-csv btc_4h.csv
"""
from __future__ import annotations

import argparse
import csv
import os
import threading
import json
import math
import sys
import time
import urllib.request
import urllib.parse
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

PAPER = True                 # live trading stays locked for this course
FEE = 0.001                  # 0.1% per side
RISK_PCT = 0.01              # 1% of paper balance per trade
STOP_PCT = 0.01              # 1% stop; target is 2R (2%)
MAX_DAILY_LOSS_R = 3.0
MAX_WEEKLY_LOSS_R = 6.0
MAX_MONTHLY_LOSS_R = 10.0
MAX_ORDERS_PER_MIN = 3
MAX_ERRORS_IN_ROW = 5
EAT = timezone(timedelta(hours=3))
LOG_FIELDS = [
    "time", "event", "symbol", "timeframe", "strategy", "price", "stop", "target", "qty",
    "r", "paper", "balance", "daily_r", "detail",
]
TIMEFRAME_MS = {
    "1m": 60_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000,
    "1h": 3_600_000, "2h": 7_200_000, "4h": 14_400_000, "1d": 86_400_000,
}
BINANCE_INTERVALS = set(TIMEFRAME_MS)
COINBASE_GRANULARITY = {
    "1m": 60, "5m": 300, "15m": 900, "1h": 3600, "1d": 86400,
}
# Coinbase has no 30m, 2h or 4h candles. Build them from 15m or 1h candles.
COINBASE_RESAMPLE = {"30m": ("15m", 1_800_000), "2h": ("1h", 7_200_000),
                     "4h": ("1h", 14_400_000)}
STRATEGIES = ("trend_pullback", "range_breakout", "breakout_retest", "mean_reversion")
STRATEGY_CHOICES = STRATEGIES + ("auto",)
MARKETS = ("crypto", "forex", "binary")
MARKET_SYMBOLS = {
    "crypto": ["BTC/USDT", "ETH/USDT", "SOL/USDT", "XRP/USDT", "BNB/USDT", "DOGE/USDT"],
    "forex": ["EUR/USD", "GBP/USD", "USD/JPY", "AUD/USD", "USD/CAD", "USD/CHF", "NZD/USD", "XAU/USD"],
    "binary": ["EUR/USD", "GBP/USD", "USD/JPY", "BTC/USDT", "ETH/USDT", "XAU/USD"],
}
YAHOO_INTERVAL = {"1m": "1m", "5m": "5m", "15m": "15m", "30m": "30m", "1h": "1h", "1d": "1d"}
YAHOO_RANGE = {"1m": "7d", "5m": "1mo", "15m": "1mo", "30m": "1mo", "1h": "3mo", "1d": "2y"}
YAHOO_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"),
    "Accept": "application/json,text/plain,*/*",
    "Accept-Language": "en-US,en;q=0.9",
}
# Last feed that returned candles for each symbol (for the dashboard).
CANDLE_FEEDS: dict[str, str] = {}
BINARY_PAYOUT = 0.85
HTF_FOR = {"1m": "15m", "5m": "1h", "15m": "1h", "30m": "4h", "1h": "4h",
           "2h": "1d", "4h": "1d", "1d": "1d"}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def eat_day() -> str:
    return datetime.now(EAT).date().isoformat()


def eat_week() -> str:
    d = datetime.now(EAT).date()
    return f"{d.isocalendar()[0]}-W{d.isocalendar()[1]:02d}"


def eat_month() -> str:
    d = datetime.now(EAT).date()
    return f"{d.year}-{d.month:02d}"


def iso(ts_ms: int) -> str:
    return datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def clean(value, limit: int = 300) -> str:
    return " ".join(str(value).split())[:limit]


def proxy_url() -> str:
    for key in ("PROXY_URL", "HTTPS_PROXY", "https_proxy", "HTTP_PROXY",
                "http_proxy", "ALL_PROXY", "all_proxy"):
        value = os.environ.get(key, "").strip()
        if value:
            return value
    return ""


def open_url(req, timeout: int = 20):
    proxy = proxy_url()
    if proxy:
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
        return opener.open(req, timeout=timeout)
    return urllib.request.urlopen(req, timeout=timeout)


# --------------------------------------------------------------------------- candles

def candle(ts: int, o: float, h: float, l: float, c: float, v: float) -> dict:
    return {"ts": int(ts), "open": float(o), "high": float(h), "low": float(l),
            "close": float(c), "volume": float(v)}


def resample_candles(rows: list[dict], step_ms: int) -> list[dict]:
    """Group candles into larger buckets (for example 1h candles into 4h)."""
    out: list[dict] = []
    for r in rows:
        bucket = (int(r["ts"]) // step_ms) * step_ms
        if out and out[-1]["ts"] == bucket:
            b = out[-1]
            b["high"] = max(b["high"], r["high"])
            b["low"] = min(b["low"], r["low"])
            b["close"] = r["close"]
            b["volume"] = b["volume"] + r["volume"]
        else:
            out.append(candle(bucket, r["open"], r["high"], r["low"], r["close"], r["volume"]))
    return out


def fetch_csv(path: Path) -> list[dict]:
    rows = []
    with path.open(newline="", encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            ts = r.get("ts") or r.get("timestamp") or r.get("time")
            if ts is None:
                raise ValueError("CSV needs a ts column (milliseconds or ISO time)")
            ts_s = str(ts).strip()
            if ts_s.isdigit():
                ts_ms = int(ts_s)
                if ts_ms < 10**12:
                    ts_ms *= 1000
            else:
                dt = datetime.fromisoformat(ts_s.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                ts_ms = int(dt.timestamp() * 1000)
            rows.append(candle(ts_ms, r["open"], r["high"], r["low"], r["close"], r.get("volume", 0)))
    rows.sort(key=lambda x: x["ts"])
    return rows


def fetch_binance(symbol: str, timeframe: str, limit: int, timeout: int = 20) -> list[dict]:
    if timeframe not in BINANCE_INTERVALS:
        raise ValueError(f"Timeframe {timeframe} is not supported by the Binance feed")
    pair = symbol.replace("/", "").replace("-", "").upper()
    url = (f"https://api.binance.com/api/v3/klines?symbol={pair}"
           f"&interval={timeframe}&limit={min(limit, 1000)}")
    req = urllib.request.Request(url, headers={"User-Agent": "top-1-trader-course-bot/1.0"})
    with open_url(req, timeout=timeout) as resp:
        raw = json.loads(resp.read().decode("utf-8"))
    rows = [candle(k[0], k[1], k[2], k[3], k[4], k[5]) for k in raw]
    now_ms = int(utc_now().timestamp() * 1000)
    step = TIMEFRAME_MS[timeframe]
    if rows and rows[-1]["ts"] + step > now_ms:
        rows.pop()
    return rows


def http_json(url: str, timeout: int = 20, headers: dict | None = None):
    hdrs = {"User-Agent": "top-1-trader-course-bot/1.0"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs)
    with open_url(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


YAHOO_HOSTS = ("https://query1.finance.yahoo.com", "https://query2.finance.yahoo.com")


def yahoo_json(path: str, timeout: int = 12):
    """Try both Yahoo hosts with browser headers. Retry once on a 429."""
    last_exc = None
    for host in YAHOO_HOSTS:
        for _ in range(2):
            try:
                return http_json(host + path, timeout, YAHOO_HEADERS)
            except urllib.error.HTTPError as exc:
                last_exc = exc
                if exc.code != 429:
                    break
                time.sleep(0.5)
            except Exception as exc:
                last_exc = exc
                break
    raise last_exc


def fetch_coinbase(symbol: str, timeframe: str, limit: int, timeout: int = 20) -> list[dict]:
    step_ms = None
    base_tf = timeframe
    if timeframe in COINBASE_RESAMPLE:
        base_tf, step_ms = COINBASE_RESAMPLE[timeframe]
    if base_tf not in COINBASE_GRANULARITY:
        raise ValueError(f"Timeframe {timeframe} is not supported by the Coinbase feed")
    base, quote = (symbol.split("/") + ["USDT"])[:2]
    if quote == "USDT":
        quote = "USD"
    if base.upper() == "XAU":
        product = "PAXG-USD"  # Pax Gold: one token tracks one troy ounce of gold
    else:
        product = f"{base}-{quote}".upper()
    gran = COINBASE_GRANULARITY[base_tf]
    url = f"https://api.exchange.coinbase.com/products/{product}/candles?granularity={gran}"
    raw = http_json(url, timeout)
    if not isinstance(raw, list):
        raise RuntimeError(f"Coinbase returned no candles for {product}")
    rows = [candle(k[0] * 1000, k[3], k[2], k[1], k[4], k[5]) for k in raw]
    rows.sort(key=lambda x: x["ts"])
    now_ms = int(utc_now().timestamp() * 1000)
    step = gran * 1000
    if rows and rows[-1]["ts"] + step > now_ms:
        rows.pop()
    if step_ms:
        rows = resample_candles(rows, step_ms)
        if rows and rows[-1]["ts"] + step_ms > now_ms:
            rows.pop()
    if len(rows) > limit:
        rows = rows[-limit:]
    return rows


def fetch_ccxt(symbol: str, timeframe: str, limit: int) -> list[dict]:
    import ccxt  # optional; install with: pip install ccxt

    params = {"enableRateLimit": True}
    p = proxy_url()
    if p:
        params["proxies"] = {"http": p, "https": p}
    ex = ccxt.binance(params)
    raw = ex.fetch_ohlcv(symbol, timeframe, limit=limit)
    rows = [candle(k[0], k[1], k[2], k[3], k[4], k[5]) for k in raw]
    step = TIMEFRAME_MS.get(timeframe, 3_600_000)
    now_ms = int(utc_now().timestamp() * 1000)
    if rows and rows[-1]["ts"] + step > now_ms:
        rows.pop()
    return rows


def yahoo_symbol(symbol: str) -> str:
    """Map BTC/USDT, EUR/USD and XAU/USD to Yahoo Finance tickers."""
    s = symbol.upper().replace(" ", "")
    if "=" in s or s.endswith("-USD"):
        return s
    if "/" in s:
        base, quote = s.split("/", 1)
        if quote in ("USD", "USDT"):
            if base in ("BTC", "ETH", "SOL", "XRP", "BNB", "DOGE", "ADA", "LTC"):
                return f"{base}-USD"
            if base == "XAU":
                return "GC=F"
        return f"{base}{quote}=X"
    return s


def fetch_yahoo(symbol: str, timeframe: str, limit: int, timeout: int = 20) -> list[dict]:
    if timeframe not in YAHOO_INTERVAL:
        raise ValueError(f"Timeframe {timeframe} is not supported by the Yahoo feed")
    ticker = urllib.parse.quote(yahoo_symbol(symbol))
    interval = YAHOO_INTERVAL[timeframe]
    path = (f"/v8/finance/chart/{ticker}"
            f"?interval={interval}&range={YAHOO_RANGE[timeframe]}&includePrePost=false")
    raw = yahoo_json(path, timeout)
    try:
        result = raw["chart"]["result"][0]
        stamps = result["timestamp"]
        quote = result["indicators"]["quote"][0]
    except Exception as exc:
        raise RuntimeError(f"Yahoo returned no candles for {symbol}: {clean(exc, 120)}")
    rows = []
    opens = quote.get("open", [])
    highs = quote.get("high", [])
    lows = quote.get("low", [])
    closes = quote.get("close", [])
    vols = quote.get("volume", [])
    for i, ts in enumerate(stamps):
        if i >= len(closes) or closes[i] is None or opens[i] is None or highs[i] is None or lows[i] is None:
            continue
        vol = vols[i] if i < len(vols) and vols[i] is not None else 0
        rows.append(candle(ts * 1000, opens[i], highs[i], lows[i], closes[i], vol))
    step = TIMEFRAME_MS.get(timeframe, 3_600_000)
    now_ms = int(utc_now().timestamp() * 1000)
    if rows and rows[-1]["ts"] + step > now_ms:
        rows.pop()
    if len(rows) > limit:
        rows = rows[-limit:]
    return rows


def fetch_frankfurter_candles(symbol: str, limit: int, timeout: int = 20) -> list[dict]:
    """Daily forex candles from the public Frankfurter (ECB) time series.

    The ECB publishes one rate per day. Open is the prior close. High and low
    come from open and close. Volume is zero. These candles are daily only.
    """
    base, quote = (symbol.upper().replace("-", "/").split("/") + ["USD"])[:2]
    if quote == "USDT":
        quote = "USD"
    if base in CRYPTO_BASES or base == "XAU":
        raise RuntimeError(f"Frankfurter has no rate for {symbol}")
    days = min(max(int(limit), 10), 365)
    start = (utc_now() - timedelta(days=days * 2 + 7)).date().isoformat()
    end = utc_now().date().isoformat()
    raw = http_json(f"https://api.frankfurter.dev/v1/{start}..{end}?base={base}&symbols={quote}", timeout)
    rates = raw.get("rates") or {}
    rows = []
    prev = None
    for day in sorted(rates):
        value = rates[day].get(quote)
        if value is None:
            continue
        ts = int(datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp() * 1000)
        close = float(value)
        open_ = close if prev is None else prev
        rows.append(candle(ts, open_, max(open_, close), min(open_, close), close, 0.0))
        prev = close
    if len(rows) > limit:
        rows = rows[-limit:]
    if not rows:
        raise RuntimeError(f"Frankfurter has no candles for {symbol}")
    return rows


def note_candle_feed(symbol: str, label: str) -> None:
    CANDLE_FEEDS[symbol.upper()] = label


def candle_feed(symbol: str) -> str:
    return CANDLE_FEEDS.get(str(symbol).upper(), "")


def fetch_candles(source: str, symbol: str, timeframe: str, limit: int,
                  csv_path: str = "", market: str = "") -> list[dict]:
    if csv_path:
        note_candle_feed(symbol, "CSV file")
        return fetch_csv(Path(csv_path))
    gold_proxy = symbol.upper().startswith("XAU")
    if source == "yahoo":
        rows = fetch_yahoo(symbol, timeframe, limit)
    elif source == "ccxt":
        rows = fetch_ccxt(symbol, timeframe, limit)
    elif source == "coinbase":
        rows = fetch_coinbase(symbol, timeframe, limit)
    elif source == "binance":
        rows = fetch_binance(symbol, timeframe, limit)
    elif market in ("forex", "binary") and not is_crypto_symbol(symbol):
        errors = []
        try:
            rows = fetch_yahoo(symbol, timeframe, limit)
            if rows:
                note_candle_feed(symbol, f"Yahoo {timeframe}")
                return rows
            errors.append("Yahoo: no candles")
        except Exception as exc:
            errors.append(f"Yahoo: {clean(exc, 120)}")
        if gold_proxy:
            try:
                rows = fetch_coinbase(symbol, timeframe, limit)
                if rows:
                    note_candle_feed(symbol, f"Coinbase PAXG {timeframe} (gold proxy)")
                    return rows
                errors.append("Coinbase PAXG: no candles")
            except Exception as exc:
                errors.append(f"Coinbase PAXG: {clean(exc, 120)}")
        if timeframe == "1d":
            try:
                rows = fetch_frankfurter_candles(symbol, limit)
                if rows:
                    note_candle_feed(symbol, "Frankfurter daily (ECB)")
                    return rows
                errors.append("Frankfurter: no candles")
            except Exception as exc:
                errors.append(f"Frankfurter: {clean(exc, 120)}")
        else:
            errors.append("no intraday forex feed worked; use timeframe 1d for ECB daily candles")
        raise RuntimeError("No forex candle feed worked: " + "; ".join(errors))
    else:
        # auto for crypto: Coinbase first (it works on US servers where Binance is blocked),
        # then Binance, then ccxt if installed, then Yahoo.
        errors = []
        rows = []
        for label, fn in (("Coinbase", fetch_coinbase), ("Binance", fetch_binance)):
            try:
                rows = fn(symbol, timeframe, limit)
                if rows:
                    break
                errors.append(f"{label}: no candles")
            except Exception as exc:
                errors.append(f"{label}: {clean(exc, 120)}")
        if not rows:
            try:
                import ccxt  # noqa: F401
                rows = fetch_ccxt(symbol, timeframe, limit)
                if not rows:
                    errors.append("ccxt: no candles")
            except ImportError:
                pass
            except Exception as exc:
                errors.append(f"ccxt: {clean(exc, 120)}")
        if not rows:
            try:
                rows = fetch_yahoo(symbol, timeframe, limit)
                if not rows:
                    errors.append("Yahoo: no candles")
            except Exception as exc:
                errors.append(f"Yahoo: {clean(exc, 120)}")
        if not rows:
            raise RuntimeError("No public candle feed worked: " + "; ".join(errors))
    if source in ("yahoo", "ccxt", "coinbase", "binance"):
        labels = {"yahoo": "Yahoo", "ccxt": "ccxt", "coinbase": "Coinbase", "binance": "Binance"}
        extra = " PAXG (gold proxy)" if (source == "coinbase" and gold_proxy) else ""
        note_candle_feed(symbol, f"{labels[source]}{extra} {timeframe}")
    return rows


# --------------------------------------------------------------------------- live market
def fetch_binance_quote(symbol: str, timeout: int = 10, host: str = "https://api.binance.com",
                        label: str = "Binance") -> dict:
    """Real-time crypto quote from a public Binance ticker."""
    pair = symbol.replace("/", "").replace("-", "").upper()
    raw = http_json(f"{host}/api/v3/ticker/24hr?symbol={pair}", timeout)
    price = float(raw["lastPrice"])
    bid = ask = None
    try:
        book = http_json(f"{host}/api/v3/ticker/bookTicker?symbol={pair}", timeout)
        bid, ask = float(book["bidPrice"]), float(book["askPrice"])
    except Exception:
        pass
    return {
        "price": price,
        "change_pct": round(float(raw.get("priceChangePercent", 0.0)), 2),
        "high": float(raw.get("highPrice", price)),
        "low": float(raw.get("lowPrice", price)),
        "volume": float(raw.get("quoteVolume", 0.0)),
        "bid": bid, "ask": ask, "source": label,
        "time": int(time.time() * 1000),
    }


def fetch_binance_us_quote(symbol: str, timeout: int = 10) -> dict:
    """Real-time crypto quote from the US Binance ticker."""
    return fetch_binance_quote(symbol, timeout, "https://api.binance.us", "Binance.US")


CRYPTO_BASES = {"BTC", "ETH", "SOL", "XRP", "BNB", "DOGE", "ADA", "LTC"}


def is_crypto_symbol(symbol: str) -> bool:
    base, _, quote = symbol.upper().partition("/")
    return base in CRYPTO_BASES and quote in ("USD", "USDT")


def fetch_coinbase_quote(symbol: str, timeout: int = 10) -> dict:
    """Real-time crypto quote from the public Coinbase Exchange ticker."""
    base, quote = (symbol.upper().replace("-", "/").split("/") + ["USD"])[:2]
    if quote == "USDT":
        quote = "USD"
    product = f"{base}-{quote}"
    stats = http_json(f"https://api.exchange.coinbase.com/products/{product}/stats", timeout)
    price = float(stats["last"])
    open_price = float(stats.get("open") or price) or price
    bid = ask = None
    try:
        book = http_json(f"https://api.exchange.coinbase.com/products/{product}/ticker", timeout)
        bid, ask = float(book["bid"]), float(book["ask"])
    except Exception:
        pass
    return {
        "price": price,
        "change_pct": round((price - open_price) / open_price * 100.0, 2),
        "high": float(stats.get("high") or price),
        "low": float(stats.get("low") or price),
        "volume": float(stats.get("volume") or 0.0),
        "bid": bid, "ask": ask, "source": "Coinbase",
        "time": int(time.time() * 1000),
    }


_CHANGE_CACHE: dict[str, tuple[float, float]] = {}


def change_from_previous_close(symbol: str, price: float) -> float:
    """Daily change percent for a forex or gold quote (cached 10 minutes)."""
    key = str(symbol).upper().replace("-", "/")
    now = time.time()
    hit = _CHANGE_CACHE.get(key)
    if hit and now - hit[0] < 600:
        base = hit[1]
        return round((price - base) / base * 100.0, 2) if base else 0.0
    base = 0.0
    try:
        if key.startswith("XAU"):
            stats = http_json("https://api.exchange.coinbase.com/products/PAXG-USD/stats", 10)
            base = float(stats.get("open") or 0.0)
        else:
            base_code, quote = (key.split("/") + ["USD"])[:2]
            day = (utc_now() - timedelta(days=1)).date().isoformat()
            raw = http_json(f"https://api.frankfurter.dev/v1/{day}?base={base_code}&symbols={quote}", 10)
            base = float((raw.get("rates") or {}).get(quote) or 0.0)
    except Exception:
        base = 0.0
    if base > 0:
        _CHANGE_CACHE[key] = (now, base)
    return round((price - base) / base * 100.0, 2) if base else 0.0


def fetch_frankfurter_quote(symbol: str, timeout: int = 10) -> dict:
    """Daily forex fallback from the public Frankfurter (ECB) feed."""
    base, quote = (symbol.upper().replace("-", "/").split("/") + ["USD"])[:2]
    if quote == "USDT":
        quote = "USD"
    if base in CRYPTO_BASES or base == "XAU":
        raise RuntimeError(f"Frankfurter has no rate for {symbol}")
    raw = http_json(f"https://api.frankfurter.dev/v1/latest?base={base}&symbols={quote}", timeout)
    rate = (raw.get("rates") or {}).get(quote)
    if rate is None:
        raise RuntimeError(f"Frankfurter has no rate for {symbol}")
    price = float(rate)
    day = raw.get("date", "")
    return {
        "price": price, "change_pct": change_from_previous_close(symbol, price),
        "high": price, "low": price, "volume": 0.0, "bid": None, "ask": None,
        "source": f"Frankfurter (ECB daily, {day})" if day else "Frankfurter (ECB daily)",
        "time": int(time.time() * 1000),
    }


def fetch_swissquote_quote(symbol: str, timeout: int = 10) -> dict:
    """Live forex and metal quote (bid/ask) from the public Swissquote feed."""
    sym = symbol.upper().replace("-", "/")
    raw = http_json(f"https://forex-data-feed.swissquote.com/public-quotes/bboquotes/instrument/{sym}", timeout)
    if not isinstance(raw, list) or not raw:
        raise RuntimeError(f"Swissquote has no quote for {symbol}")
    prices = raw[0].get("spreadProfilePrices") or []
    best = next((p for p in prices if p.get("spreadProfile") == "premium"), prices[0] if prices else None)
    if not best:
        raise RuntimeError(f"Swissquote has no price for {symbol}")
    bid, ask = float(best["bid"]), float(best["ask"])
    price = round((bid + ask) / 2.0, 5)
    return {
        "price": price, "change_pct": change_from_previous_close(symbol, price),
        "high": price, "low": price, "volume": 0.0, "bid": bid, "ask": ask,
        "source": "Swissquote", "time": int(raw[0].get("ts") or time.time() * 1000),
    }


def fetch_yahoo_quote(symbol: str, timeout: int = 10) -> dict:
    """Real-time forex, metal, or crypto quote from the public Yahoo chart feed."""
    ticker = urllib.parse.quote(yahoo_symbol(symbol))
    path = (f"/v8/finance/chart/{ticker}"
            f"?interval=1m&range=1d&includePrePost=false")
    raw = yahoo_json(path, timeout)
    try:
        result = raw["chart"]["result"][0]
        meta = result["meta"]
    except Exception as exc:
        raise RuntimeError(f"Yahoo returned no quote for {symbol}: {clean(exc, 120)}")
    price = meta.get("regularMarketPrice")
    if price is None:
        closes = result.get("indicators", {}).get("quote", [{}])[0].get("close") or []
        closes = [c for c in closes if c is not None]
        if not closes:
            raise RuntimeError(f"Yahoo returned no price for {symbol}")
        price = closes[-1]
    price = float(price)
    prev = meta.get("chartPreviousClose") or meta.get("previousClose") or price
    prev = float(prev) or price
    return {
        "price": price,
        "change_pct": round((price - prev) / prev * 100.0, 2),
        "high": float(meta.get("regularMarketDayHigh") or price),
        "low": float(meta.get("regularMarketDayLow") or price),
        "volume": float(meta.get("regularMarketVolume") or 0.0),
        "bid": meta.get("bid"), "ask": meta.get("ask"), "source": "Yahoo",
        "time": int(time.time() * 1000),
    }


def fetch_gold_quote(timeout: int = 10) -> dict:
    """Live gold (XAU/USD) fallback from the public gold-api feed."""
    raw = http_json("https://api.gold-api.com/price/XAU", timeout)
    price = float(raw["price"])
    return {
        "price": price, "change_pct": change_from_previous_close("XAU/USD", price),
        "high": price, "low": price, "volume": 0.0, "bid": None, "ask": None,
        "source": "gold-api", "time": int(time.time() * 1000),
    }


def live_quote(symbol: str, market: str = "crypto", source: str = "auto") -> dict:
    """Return a real-time quote for any supported market, with fallbacks."""
    if source == "yahoo":
        return fetch_yahoo_quote(symbol)
    if source == "binance":
        return fetch_binance_quote(symbol)
    if source == "coinbase":
        return fetch_coinbase_quote(symbol)
    crypto = market == "crypto" or is_crypto_symbol(symbol)
    chain = []
    if crypto:
        chain += [("Binance", fetch_binance_quote), ("Binance.US", fetch_binance_us_quote),
                  ("Coinbase", fetch_coinbase_quote)]
    chain.append(("Yahoo", fetch_yahoo_quote))
    if not crypto:
        chain.append(("Swissquote", fetch_swissquote_quote))
        if symbol.upper().startswith("XAU"):
            chain.append(("gold-api", lambda s: fetch_gold_quote()))
        else:
            chain.append(("Frankfurter", fetch_frankfurter_quote))
    errors = []
    for label, fn in chain:
        try:
            return fn(symbol)
        except Exception as exc:
            errors.append(f"{label}: {clean(exc, 80)}")
    raise RuntimeError("No live quote feed worked: " + "; ".join(errors))


# --------------------------------------------------------------------------- indicators

def ema(values: list[float], span: int) -> list[float]:
    if not values:
        return []
    k = 2.0 / (span + 1.0)
    out = [values[0]]
    for v in values[1:]:
        out.append(v * k + out[-1] * (1.0 - k))
    return out


def rsi(values: list[float], period: int = 14) -> list[float]:
    if len(values) < period + 1:
        return [50.0] * len(values)
    gains, losses = [], []
    for i in range(1, len(values)):
        d = values[i] - values[i - 1]
        gains.append(max(d, 0.0))
        losses.append(max(-d, 0.0))
    out = [50.0] * len(values)
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for i in range(period, len(values)):
        if i > period:
            avg_gain = (avg_gain * (period - 1) + gains[i - 1]) / period
            avg_loss = (avg_loss * (period - 1) + losses[i - 1]) / period
        rs = (avg_gain / avg_loss) if avg_loss > 0 else float("inf")
        out[i] = 100.0 - (100.0 / (1.0 + rs))
    return out


def sma(values: list[float], period: int) -> list[float]:
    out = []
    for i in range(len(values)):
        window = values[max(0, i - period + 1):i + 1]
        out.append(sum(window) / len(window))
    return out


def atr(rows: list[dict], period: int = 14) -> list[float]:
    """Average true range (Wilder smoothing)."""
    if not rows:
        return []
    trs = []
    for i, r in enumerate(rows):
        if i == 0:
            trs.append(r["high"] - r["low"])
        else:
            prev_close = rows[i - 1]["close"]
            trs.append(max(r["high"] - r["low"],
                           abs(r["high"] - prev_close),
                           abs(r["low"] - prev_close)))
    out = [0.0] * len(rows)
    if len(trs) < period:
        return [sum(trs[:i + 1]) / (i + 1) for i in range(len(trs))]
    out[period - 1] = sum(trs[:period]) / period
    for i in range(period, len(rows)):
        out[i] = (out[i - 1] * (period - 1) + trs[i]) / period
    return out


def macd(values: list[float], fast: int = 12, slow: int = 26, signal: int = 9):
    ef, es = ema(values, fast), ema(values, slow)
    line = [a - b for a, b in zip(ef, es)]
    sig = ema(line, signal)
    hist = [a - b for a, b in zip(line, sig)]
    return line, sig, hist


def stochastic(rows: list[dict], period: int = 14):
    k = []
    for i in range(len(rows)):
        window = rows[max(0, i - period + 1):i + 1]
        hi = max(r["high"] for r in window)
        lo = min(r["low"] for r in window)
        k.append(50.0 if hi == lo else 100.0 * (rows[i]["close"] - lo) / (hi - lo))
    return k, sma(k, 3)


def adx(rows: list[dict], period: int = 14) -> list[float]:
    """Approximate Wilder ADX: 0 to 100. High means a strong trend."""
    if not rows:
        return []
    tr = atr(rows, period)
    plus_dm, minus_dm = [0.0] * len(rows), [0.0] * len(rows)
    for i in range(1, len(rows)):
        up = rows[i]["high"] - rows[i - 1]["high"]
        down = rows[i - 1]["low"] - rows[i]["low"]
        plus_dm[i] = up if up > down and up > 0 else 0.0
        minus_dm[i] = down if down > up and down > 0 else 0.0
    pdi, mdi, dx = [], [], []
    for i in range(len(rows)):
        denom = tr[i] if tr[i] > 0 else 1e-9
        p = 100.0 * sma(plus_dm[:i + 1], period)[i] / denom
        m = 100.0 * sma(minus_dm[:i + 1], period)[i] / denom
        pdi.append(p)
        mdi.append(m)
        dx.append(0.0 if p + m <= 0 else 100.0 * abs(p - m) / (p + m))
    return sma(dx, period)


def with_indicators(rows: list[dict]) -> list[dict]:
    closes = [r["close"] for r in rows]
    volumes = [r["volume"] for r in rows]
    highs = [r["high"] for r in rows]
    lows = [r["low"] for r in rows]
    e20 = ema(closes, 20)
    e50 = ema(closes, 50)
    r14 = rsi(closes, 14)
    vsma = sma(volumes, 20)
    atr14 = atr(rows, 14)
    macd_line, macd_signal, macd_hist = macd(closes)
    stoch_k, stoch_d = stochastic(rows)
    adx14 = adx(rows)
    # Bollinger bands (20-period, 2 std).
    bb_mid, bb_up, bb_lo = [], [], []
    for i in range(len(closes)):
        window = closes[max(0, i - 19):i + 1]
        m = sum(window) / len(window)
        var = sum((x - m) ** 2 for x in window) / len(window)
        sd = math.sqrt(var)
        bb_mid.append(m)
        bb_up.append(m + 2 * sd)
        bb_lo.append(m - 2 * sd)
    # Box: max high / min low over last 20 bars.
    box_hi, box_lo = [], []
    for i in range(len(rows)):
        window_h = highs[max(0, i - 19):i + 1]
        window_l = lows[max(0, i - 19):i + 1]
        box_hi.append(max(window_h))
        box_lo.append(min(window_l))
    out = []
    for i, r in enumerate(rows):
        out.append({**r, "ema20": e20[i], "ema50": e50[i], "rsi14": r14[i],
                    "vol_sma20": vsma[i], "atr14": atr14[i], "bb_mid": bb_mid[i],
                    "bb_up": bb_up[i], "bb_lo": bb_lo[i], "box_hi": box_hi[i],
                    "box_lo": box_lo[i], "macd": macd_line[i],
                    "macd_signal": macd_signal[i], "macd_hist": macd_hist[i],
                    "stoch_k": stoch_k[i], "stoch_d": stoch_d[i], "adx14": adx14[i]})
    return out


# --------------------------------------------------------------------------- strategies

def trend_pullback(rows: list[dict]) -> tuple[bool, str]:
    """Playbook 1: trend pullback. Needs 50+ candles."""
    if len(rows) < 51:
        return False, "not enough candles (need 50+)"
    prev, last = rows[-2], rows[-1]
    uptrend = last["close"] > last["ema50"] and last["ema20"] > last["ema50"]
    pulled_back = prev["low"] <= prev["ema20"] * 1.005
    bullish = last["close"] > last["open"] and last["close"] > prev["high"]
    if not uptrend:
        return False, "no uptrend (price, EMA20 and EMA50 not stacked up)"
    if not pulled_back:
        return False, "no pullback to the 20 EMA"
    if not bullish:
        return False, "no bullish close above the prior high"
    stop_distance = last["close"] * STOP_PCT
    if last["close"] - last["ema20"] > 1.5 * stop_distance:
        return False, "price is too far above the 20 EMA (chasing)"
    return True, "trend pullback signal"


def range_breakout(rows: list[dict]) -> tuple[bool, str]:
    """Playbook 2: range breakout. Needs 25+ candles."""
    if len(rows) < 25:
        return False, "not enough candles (need 25+)"
    last = rows[-1]
    box_hi = max(r["high"] for r in rows[-21:-1])
    box_lo = min(r["low"] for r in rows[-21:-1])
    box_height = box_hi - box_lo
    if box_height <= 0:
        return False, "box height is zero"
    if box_height / last["close"] > 0.08:
        return False, "box too wide (not a clean range)"
    has_volume = (last["vol_sma20"] or 0) > 0
    vol_ok = (not has_volume) or last["volume"] >= 1.5 * last["vol_sma20"]
    if last["close"] <= box_hi:
        return False, "no close above resistance"
    if not vol_ok:
        return False, "breakout volume below 1.5x the 20-bar average"
    if last["close"] - box_hi > 2 * (box_hi - box_lo):
        return False, "already extended 2R past the box (chasing)"
    vol_txt = f"{last['volume'] / last['vol_sma20']:.1f}x volume" if has_volume else "volume not reported"
    return True, f"range breakout above {box_hi:.2f} on {vol_txt}"


def breakout_retest(rows: list[dict]) -> tuple[bool, str]:
    """Playbook 3: breakout retest. Needs 25+ candles."""
    if len(rows) < 25:
        return False, "not enough candles (need 25+)"
    last = rows[-1]
    prev = rows[-2]
    box_hi = max(r["high"] for r in rows[-21:-6]) if len(rows) >= 26 else max(r["high"] for r in rows[:-5])
    level = box_hi
    broke = any(r["close"] > level for r in rows[-6:-1])
    if not broke:
        return False, "no recent breakout above the level"
    retest_touch = last["low"] <= level * 1.005 and last["low"] >= level * 0.99
    bullish = last["close"] > last["open"] and last["close"] > prev["high"]
    if not retest_touch:
        return False, "no retest of the broken level"
    if not bullish:
        return False, "no bullish close on the retest"
    if last["close"] < level:
        return False, "close below the level (failed break)"
    return True, f"breakout retest holds at {level:.2f}"


def mean_reversion(rows: list[dict]) -> tuple[bool, str]:
    """Playbook 4: mean reversion in a range. Needs 25+ candles."""
    if len(rows) < 25:
        return False, "not enough candles (need 25+)"
    last = rows[-1]
    prev = rows[-2]
    trend_strength = abs(last["ema20"] - last["ema50"]) / last["close"]
    if trend_strength > 0.02:
        return False, "strong trend present (not a range)"
    at_lower = last["low"] <= last["bb_lo"] * 1.005
    if not at_lower:
        return False, "price not at the lower band"
    if last["rsi14"] >= 30:
        return False, f"RSI {last['rsi14']:.1f} not below 30"
    bullish = last["close"] > last["open"] and last["close"] > prev["high"]
    if not bullish:
        return False, "no bullish turning candle"
    if last["close"] < last["bb_lo"] and last["volume"] > 1.5 * (last["vol_sma20"] or 1e18):
        return False, "lower band broken with volume"
    return True, f"mean reversion at lower band, RSI {last['rsi14']:.1f}"


# --------------------------------------------------------------------------- directional signals

def trend_pullback_dir(rows: list[dict]) -> tuple[str | None, str]:
    if len(rows) < 51:
        return None, "not enough candles (need 50+)"
    prev, last = rows[-2], rows[-1]
    stop_distance = max(last["atr14"] * 1.5, last["close"] * 0.002)
    bull = (last["close"] > last["ema50"] and last["ema20"] > last["ema50"]
            and prev["low"] <= prev["ema20"] * 1.005
            and last["close"] > last["open"] and last["close"] > prev["high"]
            and last["close"] - last["ema20"] <= 1.5 * stop_distance)
    if bull:
        return "long", "trend pullback long"
    bear = (last["close"] < last["ema50"] and last["ema20"] < last["ema50"]
            and prev["high"] >= prev["ema20"] * 0.995
            and last["close"] < last["open"] and last["close"] < prev["low"]
            and last["ema20"] - last["close"] <= 1.5 * stop_distance)
    if bear:
        return "short", "trend pullback short"
    return None, "no trend pullback long or short setup"


def range_breakout_dir(rows: list[dict]) -> tuple[str | None, str]:
    if len(rows) < 25:
        return None, "not enough candles (need 25+)"
    last = rows[-1]
    box_hi = max(r["high"] for r in rows[-21:-1])
    box_lo = min(r["low"] for r in rows[-21:-1])
    height = box_hi - box_lo
    if height <= 0:
        return None, "box height is zero"
    if height / last["close"] > 0.08:
        return None, "box too wide (not a clean range)"
    has_volume = (last["vol_sma20"] or 0) > 0
    vol_ok = (not has_volume) or last["volume"] >= 1.5 * last["vol_sma20"]
    if not vol_ok:
        return None, "breakout volume below 1.5x the 20-bar average"
    if last["close"] > box_hi and last["close"] - box_hi <= 2 * height:
        return "long", f"range breakout long above {box_hi:.2f}"
    if last["close"] < box_lo and box_lo - last["close"] <= 2 * height:
        return "short", f"range breakout short below {box_lo:.2f}"
    return None, "no clean range breakout"


def breakout_retest_dir(rows: list[dict]) -> tuple[str | None, str]:
    if len(rows) < 25:
        return None, "not enough candles (need 25+)"
    last, prev = rows[-1], rows[-2]
    box_hi = max(r["high"] for r in rows[-21:-6]) if len(rows) >= 26 else max(r["high"] for r in rows[:-5])
    box_lo = min(r["low"] for r in rows[-21:-6]) if len(rows) >= 26 else min(r["low"] for r in rows[:-5])
    broke_up = any(r["close"] > box_hi for r in rows[-6:-1])
    if (broke_up and last["low"] <= box_hi * 1.005 and last["low"] >= box_hi * 0.99
            and last["close"] > last["open"] and last["close"] > prev["high"] and last["close"] >= box_hi):
        return "long", f"breakout retest long holds at {box_hi:.2f}"
    broke_down = any(r["close"] < box_lo for r in rows[-6:-1])
    if (broke_down and last["high"] >= box_lo * 0.995 and last["high"] <= box_lo * 1.01
            and last["close"] < last["open"] and last["close"] < prev["low"] and last["close"] <= box_lo):
        return "short", f"breakout retest short holds at {box_lo:.2f}"
    return None, "no breakout retest long or short setup"


def mean_reversion_dir(rows: list[dict]) -> tuple[str | None, str]:
    if len(rows) < 25:
        return None, "not enough candles (need 25+)"
    last, prev = rows[-1], rows[-2]
    trend_strength = abs(last["ema20"] - last["ema50"]) / last["close"]
    if trend_strength > 0.02:
        return None, "strong trend present (not a range)"
    at_lower = last["low"] <= last["bb_lo"] * 1.005
    if (at_lower and last["rsi14"] < 30 and last["close"] > last["open"]
            and last["close"] > prev["high"]
            and not (last["close"] < last["bb_lo"] and last["volume"] > 1.5 * (last["vol_sma20"] or 1e18))):
        return "long", f"mean reversion long at lower band, RSI {last['rsi14']:.1f}"
    at_upper = last["high"] >= last["bb_up"] * 0.995
    if (at_upper and last["rsi14"] > 70 and last["close"] < last["open"]
            and last["close"] < prev["low"]
            and not (last["close"] > last["bb_up"] and last["volume"] > 1.5 * (last["vol_sma20"] or 1e18))):
        return "short", f"mean reversion short at upper band, RSI {last['rsi14']:.1f}"
    return None, "no mean reversion long or short setup"


DIRECTION_FUNCS = {
    "trend_pullback": trend_pullback_dir,
    "range_breakout": range_breakout_dir,
    "breakout_retest": breakout_retest_dir,
    "mean_reversion": mean_reversion_dir,
}


def regime_for(rows: list[dict]) -> str:
    if not rows:
        return "unknown"
    last = rows[-1]
    strength = abs(last.get("ema20", last["close"]) - last.get("ema50", last["close"])) / last["close"]
    if last.get("adx14", 0) >= 22 or strength >= 0.01:
        return "trend"
    return "range"


def best_signal(rows: list[dict], htf_dir: str | None = None) -> tuple[str | None, str, str]:
    """Pick the strongest setup that fits the current market regime.

    If htf_dir is given, prefer a setup that agrees with the higher timeframe.
    If no setup agrees, keep the best setup and relax the filter instead of
    blocking every entry.
    """
    regime = regime_for(rows)
    if regime == "trend":
        order = ("trend_pullback", "range_breakout", "breakout_retest", "mean_reversion")
    else:
        order = ("mean_reversion", "range_breakout", "breakout_retest", "trend_pullback")
    reasons = []
    blocked = None
    for name in order:
        side, why = DIRECTION_FUNCS[name](rows)
        if not side:
            reasons.append(f"{name}: {why}")
            continue
        if htf_dir is None:
            return side, f"auto {name}: {why}", name
        ok, htf_why = htf_allows_side(name, htf_dir, side)
        if ok:
            return side, f"auto {name}: {why} ({htf_why})", name
        if blocked is None:
            blocked = (side, f"auto {name}: {why} (higher timeframe filter relaxed: {htf_why})", name)
        reasons.append(f"{name}: blocked by higher timeframe ({htf_why})")
    if blocked:
        return blocked
    return None, "auto: no setup; " + "; ".join(reasons[:2]), order[0]


def demand_for(rows: list[dict]) -> dict:
    """Measure market demand (buyers vs sellers) from price action and volume."""
    if not rows:
        return {"score": 50, "label": "no data", "buy_pressure": 50.0,
                "volume_ratio": 0.0, "momentum_pct": 0.0}
    if "atr14" not in rows[-1]:
        rows = with_indicators(rows)
    tail = rows[-20:]
    weighted, total = 0.0, 0.0
    for r in tail:
        rng = r["high"] - r["low"]
        clv = 0.0 if rng <= 0 else ((r["close"] - r["low"]) - (r["high"] - r["close"])) / rng
        w = max(float(r.get("volume", 0.0)), 1e-9)
        weighted += clv * w
        total += w
    pressure = weighted / total if total > 0 else 0.0
    buy_pressure = round((pressure + 1.0) / 2.0 * 100.0, 1)
    last = rows[-1]
    vsma = float(last.get("vol_sma20", 0.0) or 0.0)
    volume_ratio = round(float(last.get("volume", 0.0)) / vsma, 2) if vsma > 0 else 0.0
    look = rows[-11] if len(rows) >= 11 else rows[0]
    base = float(look["close"]) or 1e-9
    momentum_pct = round((float(last["close"]) - base) / base * 100.0, 2)
    raw = 50.0 + pressure * 50.0
    raw += (min(volume_ratio, 3.0) - 1.0) * 8.0
    raw += max(-10.0, min(10.0, momentum_pct * 5.0))
    score = int(round(max(0.0, min(100.0, raw))))
    if score >= 68 and volume_ratio >= 1.1:
        label = "strong demand"
    elif score >= 56:
        label = "demand"
    elif score <= 32 and volume_ratio >= 1.1:
        label = "strong supply"
    elif score <= 44:
        label = "supply"
    else:
        label = "balanced"
    return {"score": score, "label": label, "buy_pressure": buy_pressure,
            "volume_ratio": volume_ratio, "momentum_pct": momentum_pct}


def grade_for(score: int) -> str:
    if score >= 75:
        return "A"
    if score >= 60:
        return "B"
    if score >= 45:
        return "C"
    return "D"


def setup_score(strategy: str, side: str | None, rows: list[dict],
                htf_dir: str | None = None, demand: dict | None = None) -> int:
    """Score a setup from 0 to 100 using a confluence of many features."""
    if not side or not rows:
        return 0
    last = rows[-1]
    demand = demand or demand_for(rows)
    score = 40.0
    regime = regime_for(rows)
    if strategy == "trend_pullback":
        score += 12 if regime == "trend" else -4
    elif strategy == "mean_reversion":
        score += 12 if regime == "range" else -4
    else:
        score += 8 if regime == "trend" else 2
    adx_v = float(last.get("adx14", 0.0) or 0.0)
    if adx_v >= 25:
        score += 8
    elif adx_v >= 20:
        score += 4
    rsi_v = float(last.get("rsi14", 50.0) or 50.0)
    if strategy == "mean_reversion":
        if side == "long":
            score += 8 if rsi_v < 30 else (4 if rsi_v < 40 else -4)
        else:
            score += 8 if rsi_v > 70 else (4 if rsi_v > 60 else -4)
    elif side == "long":
        score += 6 if 40 <= rsi_v <= 65 else (-4 if rsi_v > 75 else 0)
    else:
        score += 6 if 35 <= rsi_v <= 60 else (-4 if rsi_v < 25 else 0)
    hist = float(last.get("macd_hist", 0.0) or 0.0)
    if side == "long":
        score += 6 if hist > 0 else -3
    else:
        score += 6 if hist < 0 else -3
    vol_ratio = float(demand.get("volume_ratio", 0.0) or 0.0)
    if vol_ratio >= 1.5:
        score += 6
    elif vol_ratio >= 1.0:
        score += 3
    pressure = float(demand.get("buy_pressure", 50.0) or 50.0)
    if side == "long":
        score += 10 if pressure >= 55 else (-8 if pressure <= 45 else 0)
    else:
        score += 10 if pressure <= 45 else (-8 if pressure >= 55 else 0)
    if htf_dir and htf_dir != "flat":
        if (side == "long" and htf_dir == "up") or (side == "short" and htf_dir == "down"):
            score += 10
        else:
            score -= 10
    return max(0, min(100, int(round(score))))


def signal_details(strategy: str, rows: list[dict],
                   htf_dir: str | None = None) -> tuple[str | None, str, str]:
    if strategy == "auto":
        return best_signal(rows, htf_dir)
    fn = DIRECTION_FUNCS.get(strategy)
    if not fn:
        return ("long" if signal_for(strategy, rows)[0] else None), "legacy signal", strategy
    side, why = fn(rows)
    return side, why, strategy


def direction_for(strategy: str, rows: list[dict]) -> tuple[str | None, str]:
    side, why, _ = signal_details(strategy, rows)
    return side, why


STRATEGY_FUNCS = {
    "trend_pullback": trend_pullback,
    "range_breakout": range_breakout,
    "breakout_retest": breakout_retest,
    "mean_reversion": mean_reversion,
}


def signal_for(strategy: str, rows: list[dict]) -> tuple[bool, str]:
    fn = STRATEGY_FUNCS.get(strategy, trend_pullback)
    return fn(rows)


# --------------------------------------------------------------------------- multi-timeframe

def htf_direction(htf_rows: list[dict]) -> tuple[str, str]:
    """Return (direction, reason). Direction is 'up', 'down' or 'flat'."""
    if len(htf_rows) < 51:
        return "flat", "not enough higher-timeframe candles (need 50+)"
    rows = with_indicators(htf_rows)
    last = rows[-1]
    if last["close"] > last["ema50"] and last["ema20"] > last["ema50"]:
        return "up", "higher timeframe is in an uptrend"
    if last["close"] < last["ema50"] and last["ema20"] < last["ema50"]:
        return "down", "higher timeframe is in a downtrend"
    return "flat", "higher timeframe is flat"


def htf_allows_side(strategy: str, direction: str, side: str) -> tuple[bool, str]:
    """Module 09 rule: never trade against the higher timeframe."""
    if strategy == "mean_reversion":
        if direction == "flat":
            return True, "range strategy in a flat higher timeframe"
        return False, f"range strategy needs a flat higher timeframe, got {direction}"
    if side == "short":
        if direction == "down":
            return True, "higher timeframe agrees (down)"
        if direction == "up":
            return False, "higher timeframe is up (do not sell)"
        return False, "higher timeframe is flat (skip)"
    if direction == "up":
        return True, "higher timeframe agrees (up)"
    if direction == "down":
        return False, "higher timeframe is down (do not buy)"
    return False, "higher timeframe is flat (skip)"


def htf_allows(strategy: str, direction: str) -> tuple[bool, str]:
    return htf_allows_side(strategy, direction, "long")


# --------------------------------------------------------------------------- bot

class Bot:
    def __init__(self, args):
        self.args = args
        self.strategy = getattr(args, "strategy", "trend_pullback")
        self.market = getattr(args, "market", "crypto")
        if not hasattr(args, "expiry"):
            args.expiry = 1
        if not hasattr(args, "payout"):
            args.payout = BINARY_PAYOUT
        if not hasattr(args, "no_htf"):
            args.no_htf = True
        self.log_path = Path(args.log)
        self.state_path = Path(args.state)
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.state = self.load_state()
        self.live_mode = (os.getenv("LIVE_TRADING_ENABLED") == "true"
                         and bool(os.getenv("API_KEY"))
                         and bool(os.getenv("API_SECRET")))
        self.live_executor = None
        if self.live_mode:
            try:
                import live as live_mod
                self.live_executor = live_mod.LiveExecutor(
                    exchange_id=os.getenv("EXCHANGE", "bybit"),
                    api_key=os.getenv("API_KEY"),
                    api_secret=os.getenv("API_SECRET"),
                    testnet=os.getenv("TESTNET", "true").lower() in ("1", "true", "yes"),
                    symbol=self.args.symbol,
                    proxy=os.getenv("PROXY_URL"),
                )
                print(f"Live mode ON: {os.getenv('EXCHANGE', 'bybit')} "
                      f"({'testnet' if os.getenv('TESTNET', 'true').lower() in ('1','true','yes') else 'MAINNET'})")
            except Exception as exc:
                print(f"Live executor init failed, staying in paper mode: {exc}")
                self.live_mode = False

    def default_state(self) -> dict:
        return {
            "day": eat_day(), "week": eat_week(), "month": eat_month(),
            "daily_r": 0.0, "weekly_r": 0.0, "monthly_r": 0.0,
            "balance": float(self.args.balance),
            "position": None, "last_candle_ts": 0, "entry_times": [],
            "errors_in_row": 0, "trades_today": 0, "strategy": self.strategy,
            "market": self.market, "symbol": self.args.symbol,
            "timeframe": self.args.timeframe, "wins": 0, "losses": 0,
            "closed_trades": 0, "realized_pnl": 0.0, "binary_contract": None,
            "binary_wins": 0, "binary_losses": 0, "regime": "unknown",
            "last_signal": "", "demand": {}, "live_price": 0.0, "live_at": 0,
        }

    def load_state(self) -> dict:
        if self.state_path.exists():
            try:
                state = json.loads(self.state_path.read_text(encoding="utf-8"))
                for k, v in self.default_state().items():
                    state.setdefault(k, v)
            except Exception:
                state = self.default_state()
        else:
            state = self.default_state()
        self.roll_periods(state)
        return state

    def save_state(self) -> None:
        self.state_path.write_text(json.dumps(self.state, indent=2), encoding="utf-8")

    def roll_periods(self, state: dict | None = None) -> None:
        state = self.state if state is None else state
        today, week, month = eat_day(), eat_week(), eat_month()
        if state.get("day") != today:
            state["day"] = today
            state["daily_r"] = 0.0
            state["entry_times"] = []
            state["trades_today"] = 0
        if state.get("week") != week:
            state["week"] = week
            state["weekly_r"] = 0.0
        if state.get("month") != month:
            state["month"] = month
            state["monthly_r"] = 0.0

    def log(self, event: str, **detail) -> None:
        row = {
            "time": utc_now().isoformat(timespec="seconds"),
            "event": event,
            "symbol": self.args.symbol,
            "timeframe": self.args.timeframe,
            "strategy": self.strategy,
            "price": detail.pop("price", ""),
            "stop": detail.pop("stop", ""),
            "target": detail.pop("target", ""),
            "qty": detail.pop("qty", ""),
            "r": detail.pop("r", ""),
            "paper": PAPER,
            "balance": round(self.state["balance"], 4),
            "daily_r": round(self.state["daily_r"], 4),
            "detail": clean(json.dumps(detail, default=str)) if detail else "",
        }
        row["symbol"] = self.args.symbol
        row["timeframe"] = self.args.timeframe
        new = not self.log_path.exists() or self.log_path.stat().st_size == 0
        with self.log_path.open("a", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=LOG_FIELDS)
            if new:
                w.writeheader()
            w.writerow(row)

    def kill_switch(self, reason: str) -> None:
        self.log("kill_switch", reason=reason)
        self.save_state()
        print(f"Bot stopped: {reason}")
        raise SystemExit(2)

    def check_limits(self) -> None:
        if self.state["daily_r"] <= -MAX_DAILY_LOSS_R:
            self.kill_switch("daily loss limit hit")
        if self.state["weekly_r"] <= -MAX_WEEKLY_LOSS_R:
            self.kill_switch("weekly loss limit hit")
        if self.state["monthly_r"] <= -MAX_MONTHLY_LOSS_R:
            self.kill_switch("monthly loss limit hit")

    def _fetch_htf_rows(self) -> tuple[str, list[dict]]:
        htf_tf = self.args.htf_timeframe or HTF_FOR.get(self.args.timeframe, "4h")
        if self.market in ("forex", "binary") and htf_tf not in YAHOO_INTERVAL:
            htf_tf = "1d" if self.args.timeframe == "1h" else "1h"
        try:
            htf_rows = fetch_candles(self.args.source, self.args.symbol, htf_tf,
                                     max(self.args.limit, 200), self.args.htf_csv, self.market)
            return htf_tf, htf_rows
        except Exception:
            is_fiat = self.market in ("forex", "binary") and not is_crypto_symbol(self.args.symbol)
            if is_fiat and htf_tf != "1d":
                htf_rows = fetch_candles(self.args.source, self.args.symbol, "1d",
                                         max(self.args.limit, 200), self.args.htf_csv, self.market)
                return "1d", htf_rows
            raise

    def htf_check(self, strategy: str, side: str, rows: list[dict]) -> tuple[bool, str]:
        """Module 09: higher timeframe must agree before an entry."""
        if self.args.no_htf:
            return True, "higher timeframe filter off"
        try:
            htf_tf, htf_rows = self._fetch_htf_rows()
        except Exception as exc:
            return False, f"higher timeframe unavailable: {clean(exc, 120)}"
        direction, why = htf_direction(htf_rows)
        ok, reason = htf_allows_side(strategy, direction, side)
        return ok, f"{htf_tf} {direction}: {reason}"

    def _signal_with_htf(self, rows: list[dict]) -> tuple[str | None, str, str, bool, str]:
        """Pick a signal and apply the higher-timeframe filter.

        Auto re-picks a setup that agrees with the higher timeframe. If none
        agrees, auto keeps the best setup so the filter cannot block every
        entry. Fixed strategies still obey the filter.
        """
        if self.strategy == "auto" and not self.args.no_htf:
            try:
                htf_tf, htf_rows = self._fetch_htf_rows()
            except Exception as exc:
                side, why, used = best_signal(rows)
                if side:
                    why = f"{why}; higher timeframe unavailable, filter skipped: {clean(exc, 80)}"
                return side, why, used, True, ""
            direction, _ = htf_direction(htf_rows)
            side, why, used = best_signal(rows, htf_dir=direction)
            if not side:
                return side, why, used, True, ""
            ok, reason = htf_allows_side(used, direction, side)
            note = "aligned" if ok else "filter relaxed"
            return side, f"{why}; {htf_tf} {direction}: {note}", used, True, ""
        side, why, used = signal_details(self.strategy, rows)
        if not side:
            return side, why, used, True, ""
        htf_ok, htf_why = self.htf_check(used, side, rows)
        if not htf_ok:
            return side, why, used, False, htf_why
        return side, f"{why}; {htf_why}", used, True, htf_why

    def _record_result(self, r_net: float, pnl: float) -> None:
        self.state["closed_trades"] = self.state.get("closed_trades", 0) + 1
        self.state["realized_pnl"] = round(self.state.get("realized_pnl", 0.0) + pnl, 2)
        if r_net > 0:
            self.state["wins"] = self.state.get("wins", 0) + 1
        else:
            self.state["losses"] = self.state.get("losses", 0) + 1

    def manage_position(self, pos: dict, last: dict) -> None:
        """Module 10: partial profit at 1R, breakeven stop, then trail. Long and short."""
        side = pos.get("side", "long")
        entry = float(pos["entry"])
        stop = float(pos["stop"])
        target = float(pos["target"])
        risk_per_unit = (entry - stop) if side == "long" else (stop - entry)
        if risk_per_unit <= 0:
            risk_per_unit = entry * STOP_PCT
        qty = float(pos["qty"])
        exit_price = None
        why = ""

        if side == "long":
            if last["low"] <= stop:
                exit_price, why = stop, "stop hit"
            elif last["high"] >= target:
                exit_price, why = target, "target hit (2R)"
            elif (not pos.get("partial_done")
                  and last["high"] >= entry + risk_per_unit):
                half = math.floor(qty * 0.5 * 1_000_000) / 1_000_000
                if half > 0:
                    part_price = entry + risk_per_unit
                    fees = FEE * half * (entry + part_price)
                    pnl = half * (part_price - entry) - fees
                    r_part = (part_price - entry - FEE * (entry + part_price)) / risk_per_unit
                    self.state["balance"] += pnl
                    self.state["daily_r"] += r_part * (half / qty)
                    self.state["weekly_r"] += r_part * (half / qty)
                    self.state["monthly_r"] += r_part * (half / qty)
                    pos["qty"] = round(qty - half, 6)
                    pos["partial_done"] = True
                    pos["stop"] = entry
                    self.log("paper_partial", price=part_price, qty=half, r=round(r_part, 3),
                             pnl=round(pnl, 2), detail="1R partial, stop to breakeven")
                    print(f"{iso(last['ts'])}: PAPER PARTIAL at {part_price}. "
                          f"R {r_part:+.2f}, stop moved to {entry}")
            elif pos.get("partial_done"):
                trail = last["ema20"]
                if trail > pos["stop"] and trail < last["close"]:
                    pos["stop"] = round(trail, 2)
        else:  # short
            if last["high"] >= stop:
                exit_price, why = stop, "stop hit"
            elif last["low"] <= target:
                exit_price, why = target, "target hit (2R)"
            elif (not pos.get("partial_done")
                  and last["low"] <= entry - risk_per_unit):
                half = math.floor(qty * 0.5 * 1_000_000) / 1_000_000
                if half > 0:
                    part_price = entry - risk_per_unit
                    fees = FEE * half * (entry + part_price)
                    pnl = half * (entry - part_price) - fees
                    r_part = (entry - part_price - FEE * (entry + part_price)) / risk_per_unit
                    self.state["balance"] += pnl
                    self.state["daily_r"] += r_part * (half / qty)
                    self.state["weekly_r"] += r_part * (half / qty)
                    self.state["monthly_r"] += r_part * (half / qty)
                    pos["qty"] = round(qty - half, 6)
                    pos["partial_done"] = True
                    pos["stop"] = entry
                    self.log("paper_partial", price=part_price, qty=half, r=round(r_part, 3),
                             pnl=round(pnl, 2), detail="1R partial, stop to breakeven")
                    print(f"{iso(last['ts'])}: PAPER PARTIAL at {part_price}. "
                          f"R {r_part:+.2f}, stop moved to {entry}")
            elif pos.get("partial_done"):
                trail = last["ema20"]
                if trail < pos["stop"] and trail > last["close"]:
                    pos["stop"] = round(trail, 2)

        if exit_price is not None:
            qty = float(pos["qty"])
            fees = FEE * qty * (entry + exit_price)
            if side == "long":
                pnl = qty * (exit_price - entry) - fees
                r_net = (exit_price - entry - FEE * (entry + exit_price)) / risk_per_unit if risk_per_unit > 0 else 0.0
            else:
                pnl = qty * (entry - exit_price) - fees
                r_net = (entry - exit_price - FEE * (entry + exit_price)) / risk_per_unit if risk_per_unit > 0 else 0.0
            weight = qty / float(pos.get("orig_qty", qty))
            self.state["balance"] += pnl
            self.state["daily_r"] += r_net * weight
            self.state["weekly_r"] += r_net * weight
            self.state["monthly_r"] += r_net * weight
            self.state["position"] = None
            self._record_result(r_net, pnl)
            self.log("paper_exit", price=exit_price, qty=qty, r=round(r_net, 3),
                     why=why, pnl=round(pnl, 2), opened_at=pos["opened_at"])
            print(f"{iso(last['ts'])}: PAPER EXIT {why} at {exit_price}. "
                  f"R {r_net:+.2f}, balance {self.state['balance']:.2f}")
            self.check_limits()

    def fetch_last_price(self) -> float:
        rows = fetch_candles(self.args.source, self.args.symbol, self.args.timeframe,
                             5, self.args.csv, self.market)
        if not rows:
            raise RuntimeError("no candles returned")
        rows = with_indicators(rows)
        return float(rows[-1]["close"])

    def config(self) -> dict:
        return {
            "market": self.market, "symbol": self.args.symbol,
            "timeframe": self.args.timeframe, "strategy": self.strategy,
            "expiry": int(getattr(self.args, "expiry", 1)),
            "payout": float(getattr(self.args, "payout", BINARY_PAYOUT)),
            "no_htf": bool(getattr(self.args, "no_htf", True)),
            "source": self.args.source,
        }

    def live_quote(self, force: bool = False) -> dict:
        """Cached real-time quote (2 seconds) so the dashboard stays light."""
        cache = getattr(self, "_quote_cache", None)
        now = time.time()
        if cache and not force and now - cache[0] < 2.0:
            return cache[1]
        quote = live_quote(self.args.symbol, self.market, self.args.source)
        self._quote_cache = (now, quote)
        return quote

    def live_status(self, force: bool = False) -> dict:
        """Real-time price, open trade P&L and binary contract status."""
        with self.lock:
            quote = None
            error = ""
            try:
                quote = self.live_quote(force=force)
            except Exception as exc:
                error = clean(exc, 160)
            price = quote["price"] if quote else None
            out = {
                "market": self.market, "symbol": self.args.symbol,
                "timeframe": self.args.timeframe, "strategy": self.strategy,
                "balance": round(self.state["balance"], 2),
                "quote": quote, "position": None, "binary_contract": None,
                "demand": self.state.get("demand") or {},
                "updated_at": int(time.time() * 1000),
            }
            if error:
                out["error"] = error
            pos = self.state.get("position")
            if pos and price is not None:
                side = pos.get("side", "long")
                entry = float(pos["entry"])
                stop = float(pos["stop"])
                target = float(pos["target"])
                qty = float(pos["qty"])
                risk = (entry - stop) if side == "long" else (stop - entry)
                if risk <= 0:
                    risk = entry * STOP_PCT
                move = (price - entry) if side == "long" else (entry - price)
                pnl = move * qty
                out["position"] = {
                    "side": side, "entry": entry, "price": price,
                    "qty": qty, "pnl": round(pnl, 2),
                    "r": round(move / risk, 2) if risk else 0.0,
                    "stop": stop, "target": target,
                    "stop_distance_pct": round(abs(price - stop) / price * 100.0, 2),
                    "target_distance_pct": round(abs(target - price) / price * 100.0, 2),
                    "in_profit": pnl > 0,
                }
            contract = self.state.get("binary_contract")
            if contract and price is not None:
                entry = float(contract["entry"])
                side = contract["side"]
                if price > entry:
                    outcome = "higher"
                elif price < entry:
                    outcome = "lower"
                else:
                    outcome = "tie"
                out["binary_contract"] = {
                    "side": side, "entry": entry, "price": price, "outcome": outcome,
                    "winning": outcome == side, "stake": contract["stake"],
                    "payout": contract["payout"],
                    "seconds_left": max(0, round((int(contract["settle_ts"])
                                                  - int(time.time() * 1000)) / 1000)),
                }
            return out

    def realtime_tick(self) -> dict:
        """Check the live price between candles: stop, target and binary expiry."""
        with self.lock:
            live = self.live_status(force=True)
            quote = live.get("quote")
            if not quote:
                return live
            price = float(quote["price"])
            now_ms = int(time.time() * 1000)
            pos = self.state.get("position")
            if pos:
                side = pos.get("side", "long")
                if side == "long":
                    hit_stop = price <= float(pos["stop"])
                    hit_target = price >= float(pos["target"])
                else:
                    hit_stop = price >= float(pos["stop"])
                    hit_target = price <= float(pos["target"])
                if hit_stop or hit_target:
                    try:
                        res = self.close_trade(price=price,
                                               reason="live stop" if hit_stop else "live target")
                        live["closed"] = {"kind": "stop" if hit_stop else "target", **res}
                        live["balance"] = round(self.state["balance"], 2)
                        live["position"] = None
                    except Exception as exc:
                        live["close_error"] = clean(exc, 120)
            contract = self.state.get("binary_contract")
            if contract and now_ms >= int(contract["settle_ts"]):
                try:
                    res = self._settle_binary_locked(price, "live expiry")
                    self.save_state()
                    live["settled"] = res
                    live["balance"] = round(self.state["balance"], 2)
                    live["binary_contract"] = None
                except Exception as exc:
                    live["settle_error"] = clean(exc, 120)
            self.state["live_price"] = price
            self.state["live_at"] = now_ms
            return live

    def open_trade(self, side: str = "long", price: float | None = None,
                   stop: float | None = None, target: float | None = None,
                   qty: float | None = None, strategy: str = "manual") -> dict:
        side = side.lower()
        if self.market == "binary":
            return self.open_binary(side, price=price, stake=qty)
        if side not in ("long", "short"):
            raise ValueError("side must be long or short")
        with self.lock:
            self.roll_periods()
            self.check_limits()
            if self.state.get("position") is not None:
                raise RuntimeError("a position is already open")
            if price is None:
                price = self.fetch_last_price()
            if stop is None:
                stop = (price * (1 - STOP_PCT) if side == "long"
                        else price * (1 + STOP_PCT))
            if target is None:
                target = (price * (1 + 2 * STOP_PCT) if side == "long"
                          else price * (1 - 2 * STOP_PCT))
            if qty is None:
                qty = position_size(self.state["balance"], price)
            if qty <= 0:
                raise RuntimeError("size is zero")
            entry_fee = FEE * qty * price
            self.state["balance"] -= entry_fee
            self.state["position"] = {
                "side": side, "entry": price, "stop": round(stop, 4),
                "target": round(target, 4), "qty": qty, "orig_qty": qty,
                "partial_done": False, "opened_at": int(utc_now().timestamp() * 1000),
                "candle": utc_now().isoformat(timespec="seconds"),
                "strategy": strategy,
            }
            self.state["entry_times"].append(time.time())
            self.state["trades_today"] = self.state.get("trades_today", 0) + 1
            self.log("manual_entry", price=price, stop=stop, target=target, qty=qty,
                     side=side, fee=round(entry_fee, 4), signal="manual open")
            self.save_state()
            return dict(self.state["position"])

    def close_trade(self, price: float | None = None, reason: str = "manual") -> dict:
        with self.lock:
            if self.state.get("binary_contract") is not None:
                if price is None:
                    price = self.fetch_last_price()
                res = self._settle_binary_locked(price, reason)
                self.save_state()
                self.check_limits()
                return res
            pos = self.state.get("position")
            if pos is None:
                raise RuntimeError("no open position")
            if price is None:
                price = self.fetch_last_price()
            side = pos.get("side", "long")
            entry = float(pos["entry"])
            stop = float(pos["stop"])
            qty = float(pos["qty"])
            risk_per_unit = (entry - stop) if side == "long" else (stop - entry)
            if risk_per_unit <= 0:
                risk_per_unit = entry * STOP_PCT
            fees = FEE * qty * (entry + price)
            if side == "long":
                pnl = qty * (price - entry) - fees
                r_net = (price - entry - FEE * (entry + price)) / risk_per_unit
            else:
                pnl = qty * (entry - price) - fees
                r_net = (entry - price - FEE * (entry + price)) / risk_per_unit
            weight = qty / float(pos.get("orig_qty", qty))
            self.state["balance"] += pnl
            self.state["daily_r"] += r_net * weight
            self.state["weekly_r"] += r_net * weight
            self.state["monthly_r"] += r_net * weight
            self.state["position"] = None
            self.log("manual_exit", price=price, qty=qty, r=round(r_net, 3),
                     why=reason, pnl=round(pnl, 2), opened_at=pos["opened_at"])
            self.save_state()
            self.check_limits()
            return {"price": price, "pnl": round(pnl, 2), "r": round(r_net, 3)}

    def update_trade(self, stop: float | None = None, target: float | None = None) -> dict:
        with self.lock:
            pos = self.state.get("position")
            if pos is None:
                raise RuntimeError("no open position")
            if stop is not None:
                pos["stop"] = round(float(stop), 4)
            if target is not None:
                pos["target"] = round(float(target), 4)
            self.state["position"] = pos
            self.save_state()
            return dict(pos)

    def get_position(self) -> dict | None:
        with self.lock:
            return self.state.get("position")

    def set_strategy(self, strategy: str) -> str:
        if strategy not in STRATEGY_CHOICES:
            raise ValueError("unknown strategy")
        with self.lock:
            self.strategy = strategy
            self.state["strategy"] = strategy
            self.state["last_candle_ts"] = 0
            self.save_state()
            return strategy

    def open_binary(self, side: str = "higher", price: float | None = None,
                    stake: float | None = None, settle_ts: int | None = None) -> dict:
        with self.lock:
            self.roll_periods()
            self.check_limits()
            return self._open_binary_locked(side, price, stake, settle_ts)

    def _open_binary_locked(self, side: str, price: float | None,
                            stake: float | None, settle_ts: int | None) -> dict:
        if self.state.get("binary_contract") is not None:
            raise RuntimeError("a binary contract is already open")
        side = side.lower()
        if side in ("long", "higher", "call", "buy", "up"):
            side = "higher"
        elif side in ("short", "lower", "put", "sell", "down"):
            side = "lower"
        else:
            raise ValueError("binary side must be higher (call) or lower (put)")
        step = TIMEFRAME_MS.get(self.args.timeframe, 3_600_000)
        expiry = int(getattr(self.args, "expiry", 1))
        if price is None or settle_ts is None:
            rows = fetch_candles(self.args.source, self.args.symbol, self.args.timeframe,
                                 5, self.args.csv, self.market)
            if not rows:
                raise RuntimeError("no candles returned")
            last = rows[-1]
            if price is None:
                price = float(last["close"])
            if settle_ts is None:
                settle_ts = int(last["ts"]) + step * expiry
        if price <= 0:
            raise ValueError("price must be above zero")
        balance = float(self.state["balance"])
        if stake is None:
            stake = round(balance * RISK_PCT, 2)
        stake = float(stake)
        if stake <= 0:
            raise ValueError("stake must be above zero")
        if stake > balance:
            stake = round(balance, 2)
        payout = float(getattr(self.args, "payout", BINARY_PAYOUT))
        self.state["balance"] = balance - stake
        self.state["binary_contract"] = {
            "side": side, "entry": float(price), "stake": round(stake, 2),
            "payout": payout, "settle_ts": int(settle_ts),
            "opened_at": int(utc_now().timestamp() * 1000),
            "candle": iso(int(utc_now().timestamp() * 1000)),
            "strategy": self.strategy,
        }
        self.state["entry_times"].append(time.time())
        self.state["trades_today"] = self.state.get("trades_today", 0) + 1
        self.log("binary_entry", price=price, qty=round(stake, 2),
                 detail=f"binary {side}, payout {payout:.2f}, settle at {iso(int(settle_ts))}")
        self.save_state()
        return dict(self.state["binary_contract"])

    def _settle_binary_locked(self, price: float, reason: str = "expiry") -> dict:
        contract = self.state.get("binary_contract")
        if not contract:
            raise RuntimeError("no open binary contract")
        side = contract["side"]
        entry = float(contract["entry"])
        stake = float(contract["stake"])
        payout = float(contract["payout"])
        if price > entry:
            outcome, r = "higher", payout
        elif price < entry:
            outcome, r = "lower", payout
        else:
            outcome, r = "tie", 0.0
        if outcome == side:
            pnl = stake * payout
            self.state["balance"] += stake * (1.0 + payout)
            self.state["wins"] = self.state.get("wins", 0) + 1
            self.state["binary_wins"] = self.state.get("binary_wins", 0) + 1
            result = "win"
        elif outcome == "tie":
            pnl = 0.0
            self.state["balance"] += stake
            result = "tie"
        else:
            pnl = -stake
            r = -1.0
            self.state["losses"] = self.state.get("losses", 0) + 1
            self.state["binary_losses"] = self.state.get("binary_losses", 0) + 1
            result = "loss"
        self.state["closed_trades"] = self.state.get("closed_trades", 0) + 1
        self.state["realized_pnl"] = round(self.state.get("realized_pnl", 0.0) + pnl, 2)
        self.state["daily_r"] += r
        self.state["weekly_r"] += r
        self.state["monthly_r"] += r
        self.state["binary_contract"] = None
        self.log("binary_exit", price=price, qty=round(stake, 2), r=round(r, 3),
                 why=reason, pnl=round(pnl, 2), side=side, outcome=outcome, result=result)
        print(f"{iso(int(utc_now().timestamp() * 1000))}: BINARY {result.upper()} "
              f"{side} at {price}. PnL {pnl:+.2f}, balance {self.state['balance']:.2f}")
        return {"price": price, "pnl": round(pnl, 2), "r": round(r, 3),
                "result": result, "side": side, "outcome": outcome}

    def set_config(self, cfg: dict) -> dict:
        with self.lock:
            market = cfg.get("market")
            symbol = cfg.get("symbol")
            timeframe = cfg.get("timeframe")
            strategy = cfg.get("strategy")
            expiry = cfg.get("expiry")
            payout = cfg.get("payout")
            no_htf = cfg.get("no_htf")
            if market is not None:
                market = str(market).lower().strip()
                if market not in MARKETS:
                    raise ValueError("market must be crypto, forex or binary")
            if strategy is not None:
                strategy = str(strategy).strip()
                if strategy not in STRATEGY_CHOICES:
                    raise ValueError("unknown strategy")
            if timeframe is not None:
                timeframe = str(timeframe).strip()
                if timeframe not in TIMEFRAME_MS:
                    raise ValueError("unknown timeframe")
            if expiry is not None:
                try:
                    expiry = int(expiry)
                except Exception:
                    raise ValueError("expiry must be a number of candles")
                if expiry < 1 or expiry > 100:
                    raise ValueError("expiry must be between 1 and 100 candles")
            if payout is not None:
                try:
                    payout = float(payout)
                except Exception:
                    raise ValueError("payout must be a number")
                if payout <= 0 or payout > 5:
                    raise ValueError("payout must be between 0 and 5 (0.85 = 85%)")
            new_market = market or self.market
            new_symbol = str(symbol).strip().upper() if symbol not in (None, "") else self.args.symbol
            if (market is not None and symbol in (None, "")
                    and new_symbol not in MARKET_SYMBOLS[market]):
                new_symbol = MARKET_SYMBOLS[market][0]
            new_tf = timeframe or self.args.timeframe
            if new_market != self.market or new_symbol != self.args.symbol or new_tf != self.args.timeframe:
                if (self.state.get("position") is not None
                        or self.state.get("binary_contract") is not None):
                    raise RuntimeError("close the open trade or binary contract before changing market, symbol or timeframe")
            if market is not None:
                self.market = market
                self.args.market = market
                self.state["market"] = market
            if symbol not in (None, "") or market is not None:
                self.args.symbol = new_symbol
                self.state["symbol"] = new_symbol
            if timeframe is not None:
                self.args.timeframe = timeframe
                self.state["timeframe"] = timeframe
            if strategy is not None:
                self.strategy = strategy
                self.args.strategy = strategy
                self.state["strategy"] = strategy
            if expiry is not None:
                self.args.expiry = expiry
            if payout is not None:
                self.args.payout = payout
            if no_htf is not None:
                self.args.no_htf = bool(no_htf)
            if market is not None or symbol not in (None, "") or timeframe is not None or strategy is not None:
                self.state["last_candle_ts"] = 0
                self._quote_cache = None
            self.save_state()
            return self.config()

    def scan_signals(self) -> dict:
        rows = fetch_candles(self.args.source, self.args.symbol, self.args.timeframe,
                             self.args.limit, self.args.csv, self.market)
        if not rows:
            raise RuntimeError("no candles returned")
        rows = with_indicators(rows)
        last = rows[-1]
        main_feed = candle_feed(self.args.symbol)
        htf_dir = None
        htf_note = "higher timeframe filter off"
        if not getattr(self.args, "no_htf", True):
            try:
                htf_tf, htf_rows = self._fetch_htf_rows()
                htf_dir, htf_why = htf_direction(htf_rows)
                htf_note = f"{htf_tf} {htf_dir}: {htf_why}"
            except Exception as exc:
                htf_note = "higher timeframe unavailable: " + clean(exc, 80)
        demand = demand_for(rows)
        out = {
            "market": self.market, "symbol": self.args.symbol,
            "timeframe": self.args.timeframe, "time": iso(last["ts"]),
            "source": main_feed,
            "price": last["close"], "regime": regime_for(rows),
            "adx": round(last.get("adx14", 0.0), 1), "rsi": round(last.get("rsi14", 0.0), 1),
            "demand": demand, "htf": htf_note, "signals": [],
        }
        for name in STRATEGIES:
            side, why = DIRECTION_FUNCS[name](rows)
            score = setup_score(name, side, rows, htf_dir, demand)
            out["signals"].append({
                "strategy": name, "side": side or "none", "reason": why,
                "score": score, "grade": grade_for(score) if side else "-",
            })
        if htf_dir:
            side, why, used = best_signal(rows, htf_dir=htf_dir)
        else:
            side, why, used = best_signal(rows)
        score = setup_score(used, side, rows, htf_dir, demand)
        out["best"] = {"strategy": "auto", "picked": used, "side": side or "none",
                       "reason": why, "score": score, "grade": grade_for(score) if side else "-"}
        return out

    def _scan_one(self, sym: str, market: str, tf: str) -> dict:
        rows = fetch_candles(self.args.source, sym, tf,
                             max(int(self.args.limit), 120), "", market)
        if not rows:
            raise RuntimeError("no candles")
        rows = with_indicators(rows)
        last = rows[-1]
        demand = demand_for(rows)
        side, why, used = best_signal(rows)
        score = setup_score(used, side, rows, None, demand)
        base = float(rows[-25]["close"]) if len(rows) > 24 else float(rows[0]["close"])
        change = round((float(last["close"]) - base) / base * 100.0, 2) if base else 0.0
        return {
            "symbol": sym, "price": last["close"], "change_pct": change,
            "source": candle_feed(sym),
            "regime": regime_for(rows), "adx": round(last.get("adx14", 0.0), 1),
            "rsi": round(last.get("rsi14", 0.0), 1),
            "side": side or "none", "strategy": used if side else "-",
            "reason": why, "score": score,
            "grade": grade_for(score) if side else "-", "demand": demand,
        }

    def scan_market(self) -> dict:
        """Scan every symbol in the current market and rank the best setups."""
        market = self.market
        tf = self.args.timeframe
        items, errors = [], []
        symbols = MARKET_SYMBOLS.get(market, [self.args.symbol])

        def work(sym):
            try:
                return self._scan_one(sym, market, tf), None
            except Exception as exc:
                return None, f"{sym}: {clean(exc, 140)}"

        with ThreadPoolExecutor(max_workers=min(4, max(1, len(symbols)))) as pool:
            results = list(pool.map(work, symbols))
        for item, err in results:
            if item is not None:
                items.append(item)
            if err:
                errors.append(err)
        items.sort(key=lambda it: (it["side"] != "none", it["score"],
                                   it["demand"].get("score", 0)), reverse=True)
        return {"market": market, "timeframe": tf, "items": items,
                "errors": errors, "time": utc_now().isoformat(timespec="seconds")}

    def cycle(self) -> None:
        with self.lock:
            return self._cycle()

    def _cycle(self) -> None:
        self.roll_periods()
        self.check_limits()
        if not PAPER:
            self.kill_switch("live trading is locked until 30 paper trades are reviewed")

        rows = fetch_candles(self.args.source, self.args.symbol, self.args.timeframe,
                             self.args.limit, self.args.csv, self.market)
        if not rows:
            raise RuntimeError("no candles returned")
        self.state["errors_in_row"] = 0
        rows = with_indicators(rows)
        last = rows[-1]
        self.state["regime"] = regime_for(rows)
        self.state["demand"] = demand_for(rows)
        if last["ts"] <= self.state["last_candle_ts"]:
            print(f"{iso(last['ts'])}: no new closed candle. Balance {self.state['balance']:.2f}, "
                  f"daily R {self.state['daily_r']:+.2f}")
            self.save_state()
            return

        if self.market == "binary":
            self._cycle_binary(rows, last)
        else:
            self._cycle_trade(rows, last)

        self.state["last_candle_ts"] = last["ts"]
        self.save_state()
        pos = self.state["position"]
        contract = self.state.get("binary_contract")
        if contract:
            status = f"binary {contract['side']} {contract['stake']} @ {contract['entry']}"
        elif pos:
            status = f"open {pos.get('side', 'long')} {pos['qty']} @ {pos['entry']}"
        else:
            status = "flat"
        print(f"{iso(last['ts'])}: {status}. Balance {self.state['balance']:.2f}, "
              f"daily R {self.state['daily_r']:+.2f}")

    def _check_runaway(self) -> bool:
        now_epoch = time.time()
        recent = [t for t in self.state["entry_times"] if now_epoch - t < 60]
        self.state["entry_times"] = recent
        if len(recent) >= MAX_ORDERS_PER_MIN:
            self.kill_switch("runaway orders (more than 3 entries in 60s)")
            return False
        return True

    def _cycle_binary(self, rows: list[dict], last: dict) -> None:
        contract = self.state.get("binary_contract")
        if contract:
            if last["ts"] >= int(contract["settle_ts"]):
                self._settle_binary_locked(last["close"], "expiry")
            else:
                print(f"{iso(last['ts'])}: binary {contract['side']} waits for expiry at "
                      f"{iso(int(contract['settle_ts']))}")
        if self.state.get("binary_contract") is None:
            side, why, used, htf_ok, htf_why = self._signal_with_htf(rows)
            self.state["last_signal"] = why
            if side and not htf_ok:
                self.log("skip", price=last["close"], reason=htf_why)
                print(f"{iso(last['ts'])}: signal skipped. {htf_why}")
                side = None
                why = htf_why
            if side:
                if not self._check_runaway():
                    return
                step = TIMEFRAME_MS.get(self.args.timeframe, 3_600_000)
                expiry = int(getattr(self.args, "expiry", 1))
                settle_ts = int(last["ts"]) + step * expiry
                contract = self._open_binary_locked(side, last["close"], None, settle_ts)
                print(f"{iso(last['ts'])}: BINARY ENTRY {contract['side']} at {contract['entry']}, "
                      f"stake {contract['stake']}, settle {iso(settle_ts)} ({why})")
            else:
                self.log("no_signal", price=last["close"], reason=why)

    def _enter_position(self, side: str, price: float, stop: float, target: float,
                        qty: float, used: str, why: str, ts: int) -> None:
        if not self.live_mode or self.live_executor is None:
            entry_fee = FEE * qty * price
            self.state["balance"] -= entry_fee
            self.state["position"] = {
                "side": side, "entry": price, "stop": stop, "target": target, "qty": qty,
                "orig_qty": qty, "partial_done": False,
                "opened_at": ts, "candle": iso(ts),
                "strategy": self.strategy, "signal_strategy": used,
            }
            self.state["entry_times"].append(time.time())
            self.state["trades_today"] += 1
            self.log("paper_entry", price=price, stop=stop, target=target,
                     qty=qty, fee=round(entry_fee, 4), side=side,
                     candle=iso(ts), signal=why)
            print(f"{iso(ts)}: PAPER ENTRY {side} ({used}) at {price}, "
                  f"stop {stop}, target {target}, qty {qty}")
            return
        # live mode: place real orders on the exchange
        try:
            if side == "long":
                self.live_executor.place_market_buy(qty)
            else:
                self.live_executor.place_market_sell(qty)
            self.live_executor.place_stop_loss(stop, qty)
            self.live_executor.place_take_profit(target, qty)
            entry_fee = FEE * qty * price
            self.state["balance"] -= entry_fee
            self.state["position"] = {
                "side": side, "entry": price, "stop": stop, "target": target, "qty": qty,
                "orig_qty": qty, "partial_done": True,
                "opened_at": ts, "candle": iso(ts),
                "strategy": self.strategy, "signal_strategy": used,
                "live": True,
            }
            self.state["entry_times"].append(time.time())
            self.state["trades_today"] += 1
            self.log("live_entry", price=price, stop=stop, target=target,
                     qty=qty, fee=round(entry_fee, 4), side=side,
                     candle=iso(ts), signal=why)
            print(f"{iso(ts)}: LIVE ENTRY {side} ({used}) at {price}, "
                  f"stop {stop}, target {target}, qty {qty}")
        except Exception as exc:
            self.log("live_entry_error", detail=clean(exc, 200))
            print(f"{iso(ts)}: LIVE ENTRY FAILED: {clean(exc, 200)}")

    def _check_live_position(self, last: dict) -> None:
        """In live mode, detect if the exchange closed the position."""
        pos = self.state.get("position")
        if not pos or not self.live_executor:
            return
        try:
            positions = self.live_executor.fetch_positions()
            still_open = False
            for p in positions:
                contracts = p.get("contracts") or p.get("size") or 0
                try:
                    if abs(float(contracts)) > 0:
                        still_open = True
                        break
                except Exception:
                    pass
            if still_open:
                return
            # closed on exchange: record exit at last close
            exit_price = float(last["close"])
            entry = float(pos["entry"])
            qty = float(pos["qty"])
            side = pos["side"]
            if side == "long":
                pnl = (exit_price - entry) * qty
            else:
                pnl = (entry - exit_price) * qty
            fee = FEE * qty * exit_price
            self.state["balance"] += pnl - fee
            r = pnl / max(1e-9, abs(entry - pos["stop"]) * qty) if pos.get("stop") else 0.0
            self.state["daily_r"] += r
            self.state["closed_trades"] += 1
            if pnl >= 0:
                self.state["wins"] += 1
            else:
                self.state["losses"] += 1
            self.state["realized_pnl"] += pnl
            self.state["position"] = None
            self.log("live_close", price=exit_price, pnl=round(pnl, 4),
                     r=round(r, 4), side=side)
            print(f"{iso(last['ts'])}: LIVE CLOSE {side} at {exit_price}, PnL {pnl:.2f}")
        except Exception as exc:
            print(f"live position check failed: {clean(exc, 120)}")

    def _cycle_trade(self, rows: list[dict], last: dict) -> None:
        pos = self.state.get("position")
        if pos:
            if pos.get("live") and self.live_mode and self.live_executor is not None:
                self._check_live_position(last)
            else:
                self.manage_position(pos, last)
        if self.state.get("position") is None:
            side, why, used, htf_ok, htf_why = self._signal_with_htf(rows)
            self.state["last_signal"] = why
            if side and not htf_ok:
                self.log("skip", price=last["close"], reason=htf_why)
                print(f"{iso(last['ts'])}: signal skipped. {htf_why}")
                side = None
                why = htf_why
            if side:
                if not self._check_runaway():
                    return
                price = last["close"]
                atr_dist = last["atr14"] * 1.5 if last.get("atr14") else 0.0
                stop_dist = min(max(atr_dist, price * 0.002), price * 0.03)
                stop_pct = stop_dist / price
                if side == "long":
                    stop = round(price - stop_dist, 4)
                    target = round(price + 2 * stop_dist, 4)
                else:
                    stop = round(price + stop_dist, 4)
                    target = round(price - 2 * stop_dist, 4)
                qty = position_size(self.state["balance"], price, stop_pct)
                if qty <= 0:
                    self.log("skip", price=price, reason="size is zero")
                else:
                    self._enter_position(side, price, stop, target, qty, used, why, last["ts"])
            else:
                self.log("no_signal", price=last["close"], reason=why)

    def run(self) -> None:
        if self.args.once:
            try:
                self.cycle()
            except SystemExit:
                raise
            except Exception as exc:
                self.state["errors_in_row"] += 1
                self.log("error", detail=clean(exc))
                self.save_state()
                print(f"Error: {clean(exc)}", file=sys.stderr)
                raise SystemExit(1)
            return
        print(f"Paper bot running. {self.args.symbol} {self.args.timeframe} "
              f"[{self.strategy}]. Loop every {self.args.interval}s. Press Ctrl+C to stop.")
        while True:
            try:
                self.cycle()
            except SystemExit:
                raise
            except KeyboardInterrupt:
                self.save_state()
                print("Stopped by user. State saved.")
                return
            except Exception as exc:
                self.state["errors_in_row"] += 1
                self.log("error", detail=clean(exc))
                self.save_state()
                print(f"Error: {clean(exc)}", file=sys.stderr)
                if self.state["errors_in_row"] >= MAX_ERRORS_IN_ROW:
                    self.kill_switch("API errors")
            time.sleep(self.args.interval)


def position_size(balance: float, price: float, stop_pct: float = STOP_PCT) -> float:
    risk_amount = balance * RISK_PCT
    per_unit_risk = price * stop_pct
    if per_unit_risk <= 0 or price <= 0:
        return 0.0
    qty = min(risk_amount / per_unit_risk, balance / price)
    return math.floor(qty * 1_000_000) / 1_000_000


def main(argv=None) -> int:
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description="Paper trading bot for the Top 1% Trader Course.")
    ap.add_argument("--market", default="crypto", choices=list(MARKETS),
                    help="crypto, forex, or binary (paper binary options)")
    ap.add_argument("--symbol", default="BTC/USDT")
    ap.add_argument("--timeframe", default="1h", choices=sorted(TIMEFRAME_MS))
    ap.add_argument("--limit", type=int, default=200, help="candles to fetch (50 to 1000)")
    ap.add_argument("--balance", type=float, default=1000.0, help="starting paper balance in USDT")
    ap.add_argument("--source", default="auto", choices=["auto", "yahoo", "binance", "coinbase", "ccxt"])
    ap.add_argument("--expiry", type=int, default=1, help="binary expiry in candles (1 to 100)")
    ap.add_argument("--payout", type=float, default=BINARY_PAYOUT, help="binary payout as a fraction (0.85 = 85%%)")
    ap.add_argument("--proxy", default="", help="HTTP/HTTPS proxy URL for data and exchange calls")
    ap.add_argument("--csv", default="", help="read candles from a CSV file instead of the network")
    ap.add_argument("--htf-csv", default="", help="higher timeframe candles CSV (Module 09 filter)")
    ap.add_argument("--htf-timeframe", default="", help="higher timeframe (default: 4h for 1h)")
    ap.add_argument("--no-htf", action="store_true", help="turn off the higher timeframe filter")
    ap.add_argument("--state", default=str(here / "paper_state.json"))
    ap.add_argument("--log", default=str(here / "bot_log.csv"))
    ap.add_argument("--strategy", default="trend_pullback", choices=sorted(STRATEGY_CHOICES),
                    help="strategy playbook to run, or auto to pick the best setup")
    ap.add_argument("--once", action="store_true", help="run one cycle and exit")
    ap.add_argument("--loop", action="store_true", help="run continuously (default if --once is absent)")
    ap.add_argument("--interval", type=int, default=60, help="seconds between cycles in loop mode")
    args = ap.parse_args(argv)
    if args.proxy:
        os.environ["PROXY_URL"] = args.proxy
    args.limit = max(50, min(args.limit, 1000))
    args.interval = max(10, args.interval)
    args.expiry = max(1, min(args.expiry, 100))
    args.payout = max(0.01, min(args.payout, 5.0))
    Bot(args).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
