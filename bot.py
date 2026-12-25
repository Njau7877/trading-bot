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
import json
import math
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

PAPER = True
FEE = 0.001
RISK_PCT = 0.01
STOP_PCT = 0.01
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
    "1m": 60, "5m": 300, "15m": 900, "1h": 3600, "2h": 7200,
    "4h": 14400, "1d": 86400,
}
STRATEGIES = ("trend_pullback", "range_breakout", "breakout_retest", "mean_reversion")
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


def candle(ts, o, h, l, c, v):
    return {"ts": int(ts), "open": float(o), "high": float(h), "low": float(l),
            "close": float(c), "volume": float(v)}


def fetch_csv(path):
    rows = []
    with path.open(newline="", encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            ts = r.get("ts") or r.get("timestamp") or r.get("time")
            if ts is None:
                raise ValueError("CSV needs a ts column")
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


def fetch_binance(symbol, timeframe, limit, timeout=20):
    if timeframe not in BINANCE_INTERVALS:
        raise ValueError(f"Timeframe {timeframe} not supported")
    pair = symbol.replace("/", "").replace("-", "").upper()
    url = f"https://api.binance.com/api/v3/klines?symbol={pair}&interval={timeframe}&limit={min(limit, 1000)}"
    req = urllib.request.Request(url, headers={"User-Agent": "trading-bot/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = json.loads(resp.read().decode("utf-8"))
    rows = [candle(k[0], k[1], k[2], k[3], k[4], k[5]) for k in raw]
    now_ms = int(utc_now().timestamp() * 1000)
    step = TIMEFRAME_MS[timeframe]
    if rows and rows[-1]["ts"] + step > now_ms:
        rows.pop()
    return rows


def http_json(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "trading-bot/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_coinbase(symbol, timeframe, limit, timeout=20):
    if timeframe not in COINBASE_GRANULARITY:
        raise ValueError(f"Timeframe {timeframe} not supported")
    base, quote = (symbol.split("/") + ["USDT"])[:2]
    if quote == "USDT":
        quote = "USD"
    product = f"{base}-{quote}".upper()
    gran = COINBASE_GRANULARITY[timeframe]
    url = f"https://api.exchange.coinbase.com/products/{product}/candles?granularity={gran}"
    raw = http_json(url, timeout)
    if not isinstance(raw, list):
        raise RuntimeError(f"Coinbase returned no candles for {product}")
    rows = [candle(k[0] * 1000, k[3], k[2], k[1], k[4], k[5]) for k in raw]
    rows.sort(key=lambda x: x["ts"])
    if len(rows) > limit:
        rows = rows[-limit:]
    now_ms = int(utc_now().timestamp() * 1000)
    step = gran * 1000
    if rows and rows[-1]["ts"] + step > now_ms:
        rows.pop()
    return rows


def fetch_ccxt(symbol, timeframe, limit):
    import ccxt
    ex = ccxt.binance({"enableRateLimit": True})
    raw = ex.fetch_ohlcv(symbol, timeframe, limit=limit)
    rows = [candle(k[0], k[1], k[2], k[3], k[4], k[5]) for k in raw]
    step = TIMEFRAME_MS.get(timeframe, 3_600_000)
    now_ms = int(utc_now().timestamp() * 1000)
    if rows and rows[-1]["ts"] + step > now_ms:
        rows.pop()
    return rows


def fetch_candles(source, symbol, timeframe, limit, csv_path=""):
    if csv_path:
        return fetch_csv(Path(csv_path))
    if source == "ccxt":
        return fetch_ccxt(symbol, timeframe, limit)
    if source == "coinbase":
        return fetch_coinbase(symbol, timeframe, limit)
    if source == "binance":
        return fetch_binance(symbol, timeframe, limit)
    try:
        import ccxt  # noqa: F401
        return fetch_ccxt(symbol, timeframe, limit)
    except ImportError:
        pass
    errors = []
    for label, fn in (("Binance", fetch_binance), ("Coinbase", fetch_coinbase)):
        try:
            rows = fn(symbol, timeframe, limit)
            if rows:
                return rows
            errors.append(f"{label}: no candles")
        except Exception as exc:
            errors.append(f"{label}: {clean(exc, 120)}")
    raise RuntimeError("No public candle feed worked: " + "; ".join(errors))


def ema(values, span):
    if not values:
        return []
    k = 2.0 / (span + 1.0)
    out = [values[0]]
    for v in values[1:]:
        out.append(v * k + out[-1] * (1.0 - k))
    return out


def rsi(values, period=14):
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


def sma(values, period):
    out = []
    for i in range(len(values)):
        window = values[max(0, i - period + 1):i + 1]
        out.append(sum(window) / len(window))
    return out


def atr(rows, period=14):
    if not rows:
        return []
    trs = []
    for i, r in enumerate(rows):
        if i == 0:
            trs.append(r["high"] - r["low"])
        else:
            prev_close = rows[i - 1]["close"]
            trs.append(max(r["high"] - r["low"], abs(r["high"] - prev_close), abs(r["low"] - prev_close)))
    out = [0.0] * len(rows)
    if len(trs) < period:
        return [sum(trs[:i + 1]) / (i + 1) for i in range(len(trs))]
    out[period - 1] = sum(trs[:period]) / period
    for i in range(period, len(rows)):
        out[i] = (out[i - 1] * (period - 1) + trs[i]) / period
    return out


def with_indicators(rows):
    closes = [r["close"] for r in rows]
    volumes = [r["volume"] for r in rows]
    highs = [r["high"] for r in rows]
    lows = [r["low"] for r in rows]
    e20 = ema(closes, 20)
    e50 = ema(closes, 50)
    r14 = rsi(closes, 14)
    vsma = sma(volumes, 20)
    atr14 = atr(rows, 14)
    bb_mid, bb_up, bb_lo = [], [], []
    for i in range(len(closes)):
        window = closes[max(0, i - 19):i + 1]
        m = sum(window) / len(window)
        var = sum((x - m) ** 2 for x in window) / len(window)
        sd = math.sqrt(var)
        bb_mid.append(m)
        bb_up.append(m + 2 * sd)
        bb_lo.append(m - 2 * sd)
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
                    "box_lo": box_lo[i]})
    return out


def trend_pullback(rows):
    if len(rows) < 51:
        return False, "not enough candles (need 50+)"
    prev, last = rows[-2], rows[-1]
    uptrend = last["close"] > last["ema50"] and last["ema20"] > last["ema50"]
    pulled_back = prev["low"] <= prev["ema20"] * 1.005
    bullish = last["close"] > last["open"] and last["close"] > prev["high"]
    if not uptrend:
        return False, "no uptrend"
    if not pulled_back:
        return False, "no pullback to the 20 EMA"
    if not bullish:
        return False, "no bullish close above the prior high"
    stop_distance = last["close"] * STOP_PCT
    if last["close"] - last["ema20"] > 1.5 * stop_distance:
        return False, "price too far above the 20 EMA (chasing)"
    return True, "trend pullback signal"


def range_breakout(rows):
    if len(rows) < 25:
        return False, "not enough candles (need 25+)"
    last = rows[-1]
    box_hi = max(r["high"] for r in rows[-21:-1])
    box_lo = min(r["low"] for r in rows[-21:-1])
    box_height = box_hi - box_lo
    if box_height <= 0:
        return False, "box height is zero"
    if box_height / last["close"] > 0.08:
        return False, "box too wide"
    vol_ok = last["volume"] >= 1.5 * (last["vol_sma20"] or 1.0)
    if last["close"] <= box_hi:
        return False, "no close above resistance"
    if not vol_ok:
        return False, "breakout volume too low"
    if last["close"] - box_hi > 2 * (box_hi - box_lo):
        return False, "already extended 2R (chasing)"
    return True, f"range breakout above {box_hi:.2f}"


def breakout_retest(rows):
    if len(rows) < 25:
        return False, "not enough candles (need 25+)"
    last = rows[-1]
    prev = rows[-2]
    box_hi = max(r["high"] for r in rows[-21:-6]) if len(rows) >= 26 else max(r["high"] for r in rows[:-5])
    level = box_hi
    broke = any(r["close"] > level for r in rows[-6:-1])
    if not broke:
        return False, "no recent breakout"
    retest_touch = last["low"] <= level * 1.005 and last["low"] >= level * 0.99
    bullish = last["close"] > last["open"] and last["close"] > prev["high"]
    if not retest_touch:
        return False, "no retest of the level"
    if not bullish:
        return False, "no bullish close on retest"
    if last["close"] < level:
        return False, "close below level (failed break)"
    return True, f"breakout retest holds at {level:.2f}"


def mean_reversion(rows):
    if len(rows) < 25:
        return False, "not enough candles (need 25+)"
    last = rows[-1]
    prev = rows[-2]
    trend_strength = abs(last["ema20"] - last["ema50"]) / last["close"]
    if trend_strength > 0.02:
        return False, "strong trend present"
    at_lower = last["low"] <= last["bb_lo"] * 1.005
    if not at_lower:
        return False, "price not at lower band"
    if last["rsi14"] >= 30:
        return False, f"RSI {last['rsi14']:.1f} not below 30"
    bullish = last["close"] > last["open"] and last["close"] > prev["high"]
    if not bullish:
        return False, "no bullish turning candle"
    if last["close"] < last["bb_lo"] and last["volume"] > 1.5 * (last["vol_sma20"] or 1.0):
        return False, "lower band broken with volume"
    return True, f"mean reversion, RSI {last['rsi14']:.1f}"


STRATEGY_FUNCS = {
    "trend_pullback": trend_pullback,
    "range_breakout": range_breakout,
    "breakout_retest": breakout_retest,
    "mean_reversion": mean_reversion,
}


def signal_for(strategy, rows):
    fn = STRATEGY_FUNCS.get(strategy, trend_pullback)
    return fn(rows)


def htf_direction(htf_rows):
    if len(htf_rows) < 51:
        return "flat", "not enough higher-timeframe candles"
    rows = with_indicators(htf_rows)
    last = rows[-1]
    if last["close"] > last["ema50"] and last["ema20"] > last["ema50"]:
        return "up", "higher timeframe uptrend"
    if last["close"] < last["ema50"] and last["ema20"] < last["ema50"]:
        return "down", "higher timeframe downtrend"
    return "flat", "higher timeframe flat"


def htf_allows(strategy, direction):
    if strategy == "mean_reversion":
        if direction == "flat":
            return True, "range strategy in flat higher timeframe"
        return False, f"range strategy needs flat, got {direction}"
    if direction == "up":
        return True, "higher timeframe agrees (up)"
    if direction == "down":
        return False, "higher timeframe is down"
    return False, "higher timeframe is flat (skip)"


class Bot:
    def __init__(self, args):
        self.args = args
        self.strategy = args.strategy
        self.log_path = Path(args.log)
        self.state_path = Path(args.state)
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state = self.load_state()

    def default_state(self):
        return {
            "day": eat_day(), "week": eat_week(), "month": eat_month(),
            "daily_r": 0.0, "weekly_r": 0.0, "monthly_r": 0.0,
            "balance": float(self.args.balance),
            "position": None, "last_candle_ts": 0, "entry_times": [],
            "errors_in_row": 0, "trades_today": 0, "strategy": self.strategy,
        }

    def load_state(self):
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

    def save_state(self):
        self.state_path.write_text(json.dumps(self.state, indent=2), encoding="utf-8")

    def roll_periods(self, state=None):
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

    def log(self, event, **detail):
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
        new = not self.log_path.exists() or self.log_path.stat().st_size == 0
        with self.log_path.open("a", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=LOG_FIELDS)
            if new:
                w.writeheader()
            w.writerow(row)

    def kill_switch(self, reason):
        self.log("kill_switch", reason=reason)
        self.save_state()
        print(f"Bot stopped: {reason}")
        raise SystemExit(2)

    def check_limits(self):
        if self.state["daily_r"] <= -MAX_DAILY_LOSS_R:
            self.kill_switch("daily loss limit hit")
        if self.state["weekly_r"] <= -MAX_WEEKLY_LOSS_R:
            self.kill_switch("weekly loss limit hit")
        if self.state["monthly_r"] <= -MAX_MONTHLY_LOSS_R:
            self.kill_switch("monthly loss limit hit")

    def htf_check(self, rows):
        if self.args.no_htf:
            return True, "higher timeframe filter off"
        htf_tf = self.args.htf_timeframe or HTF_FOR.get(self.args.timeframe, "4h")
        try:
            htf_rows = fetch_candles(self.args.source, self.args.symbol, htf_tf,
                                     max(self.args.limit, 200), self.args.htf_csv)
        except Exception as exc:
            return False, f"higher timeframe unavailable: {clean(exc, 120)}"
        direction, why = htf_direction(htf_rows)
        ok, reason = htf_allows(self.strategy, direction)
        return ok, f"{htf_tf} {direction}: {reason}"

    def manage_position(self, pos, last):
        entry = float(pos["entry"])
        stop = float(pos["stop"])
        target = float(pos["target"])
        risk_per_unit = entry - stop
        qty = float(pos["qty"])
        exit_price = None
        why = ""
        if last["low"] <= stop:
            exit_price, why = stop, "stop hit"
        elif last["high"] >= target:
            exit_price, why = target, "target hit (2R)"
        elif not pos.get("partial_done") and last["high"] >= entry + risk_per_unit:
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
                print(f"{iso(last['ts'])}: PAPER PARTIAL at {part_price}. R {r_part:+.2f}, stop to {entry}")
        elif pos.get("partial_done"):
            trail = last["ema20"]
            if trail > pos["stop"] and trail < last["close"]:
                pos["stop"] = round(trail, 2)
        if exit_price is not None:
            qty = float(pos["qty"])
            fees = FEE * qty * (entry + exit_price)
            pnl = qty * (exit_price - entry) - fees
            r_net = (exit_price - entry - FEE * (entry + exit_price)) / risk_per_unit if risk_per_unit > 0 else 0.0
            weight = qty / float(pos.get("orig_qty", qty))
            self.state["balance"] += pnl
            self.state["daily_r"] += r_net * weight
            self.state["weekly_r"] += r_net * weight
            self.state["monthly_r"] += r_net * weight
            self.state["position"] = None
            self.log("paper_exit", price=exit_price, qty=qty, r=round(r_net, 3),
                     why=why, pnl=round(pnl, 2), opened_at=pos["opened_at"])
            print(f"{iso(last['ts'])}: PAPER EXIT {why} at {exit_price}. R {r_net:+.2f}, balance {self.state['balance']:.2f}")
            self.check_limits()

    def cycle(self):
        self.roll_periods()
        self.check_limits()
        if not PAPER:
            self.kill_switch("live trading is locked")
        rows = fetch_candles(self.args.source, self.args.symbol, self.args.timeframe,
                             self.args.limit, self.args.csv)
        if not rows:
            raise RuntimeError("no candles returned")
        self.state["errors_in_row"] = 0
        rows = with_indicators(rows)
        last = rows[-1]
        if last["ts"] <= self.state["last_candle_ts"]:
            print(f"{iso(last['ts'])}: no new closed candle. Balance {self.state['balance']:.2f}, daily R {self.state['daily_r']:+.2f}")
            self.save_state()
            return
        pos = self.state["position"]
        if pos:
            self.manage_position(pos, last)
        if self.state["position"] is None:
            ok, why = signal_for(self.strategy, rows)
            if ok:
                htf_ok, htf_why = self.htf_check(rows)
                if not htf_ok:
                    self.log("skip", price=last["close"], reason=htf_why)
                    print(f"{iso(last['ts'])}: signal skipped. {htf_why}")
                    ok = False
                else:
                    why = f"{why}; {htf_why}"
            if ok:
                now_epoch = time.time()
                recent = [t for t in self.state["entry_times"] if now_epoch - t < 60]
                self.state["entry_times"] = recent
                if len(recent) >= MAX_ORDERS_PER_MIN:
                    self.kill_switch("runaway orders")
                price = last["close"]
                stop = round(price * (1 - STOP_PCT), 2)
                target = round(price + 2 * (price - stop), 2)
                qty = position_size(self.state["balance"], price)
                if qty <= 0:
                    self.log("skip", price=price, reason="size is zero")
                else:
                    entry_fee = FEE * qty * price
                    self.state["balance"] -= entry_fee
                    self.state["position"] = {
                        "entry": price, "stop": stop, "target": target, "qty": qty,
                        "orig_qty": qty, "partial_done": False,
                        "opened_at": last["ts"], "candle": iso(last["ts"]),
                        "strategy": self.strategy,
                    }
                    self.state["entry_times"].append(now_epoch)
                    self.state["trades_today"] += 1
                    self.log("paper_entry", price=price, stop=stop, target=target,
                             qty=qty, fee=round(entry_fee, 4), candle=iso(last["ts"]),
                             signal=why)
                    print(f"{iso(last['ts'])}: PAPER ENTRY ({self.strategy}) at {price}, stop {stop}, target {target}, qty {qty}")
            else:
                self.log("no_signal", price=last["close"], reason=why)
        self.state["last_candle_ts"] = last["ts"]
        self.save_state()
        pos = self.state["position"]
        status = f"open {pos['qty']} @ {pos['entry']}" if pos else "flat"
        print(f"{iso(last['ts'])}: {status}. Balance {self.state['balance']:.2f}, daily R {self.state['daily_r']:+.2f}")

    def run(self):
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
        print(f"Paper bot running. {self.args.symbol} {self.args.timeframe} [{self.strategy}]. Loop every {self.args.interval}s. Ctrl+C stops.")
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


def position_size(balance, price):
    risk_amount = balance * RISK_PCT
    per_unit_risk = price * STOP_PCT
    if per_unit_risk <= 0 or price <= 0:
        return 0.0
    qty = min(risk_amount / per_unit_risk, balance / price)
    return math.floor(qty * 1_000_000) / 1_000_000


def main(argv=None):
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description="Paper trading bot for the Top 1% Trader Course.")
    ap.add_argument("--symbol", default="BTC/USDT")
    ap.add_argument("--timeframe", default="1h", choices=sorted(TIMEFRAME_MS))
    ap.add_argument("--limit", type=int, default=200)
    ap.add_argument("--balance", type=float, default=1000.0)
    ap.add_argument("--source", default="auto", choices=["auto", "binance", "coinbase", "ccxt"])
    ap.add_argument("--csv", default="")
    ap.add_argument("--htf-csv", default="")
    ap.add_argument("--htf-timeframe", default="")
    ap.add_argument("--no-htf", action="store_true")
    ap.add_argument("--state", default=str(here / "paper_state.json"))
    ap.add_argument("--log", default=str(here / "bot_log.csv"))
    ap.add_argument("--strategy", default="trend_pullback", choices=sorted(STRATEGIES))
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--loop", action="store_true")
    ap.add_argument("--interval", type=int, default=60)
    args = ap.parse_args(argv)
    args.limit = max(50, min(args.limit, 1000))
    args.interval = max(10, args.interval)
    Bot(args).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
