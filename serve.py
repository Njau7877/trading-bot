#!/usr/bin/env python3
"""Web entry point for Render (and other hosts that need an HTTP port).

Runs the paper bot in a background thread and serves a high-end fintech UI on $PORT.
The bot never places real orders (PAPER = True is fixed in bot.py).
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import bot

STATUS = {
    "started_at": None,
    "running": False,
    "symbol": os.getenv("SYMBOL", "BTC/USDT"),
    "timeframe": os.getenv("TIMEFRAME", "1h"),
    "strategy": os.getenv("STRATEGY", "trend_pullback"),
    "balance": float(os.getenv("BALANCE", "1000")),
    "last_run": None,
    "trades": 0,
    "errors": 0,
}
LOG_PATH = "/tmp/bot_log.csv"
STATE_PATH = "/tmp/paper_state.json"


def run_bot():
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
        state=STATE_PATH,
        log=LOG_PATH,
        strategy=os.getenv("STRATEGY", "trend_pullback"),
        once=False,
        loop=True,
        interval=60,
    )
    args.limit = max(50, min(args.limit, 1000))
    args.interval = max(10, args.interval)
    STATUS["started_at"] = time.time()
    STATUS["running"] = True
    STATUS["symbol"] = args.symbol
    STATUS["timeframe"] = args.timeframe
    STATUS["strategy"] = args.strategy
    STATUS["balance"] = args.balance
    try:
        b = bot.Bot(args)
        b.run()
    except Exception as exc:
        STATUS["running"] = False
        STATUS["last_error"] = str(exc)


threading.Thread(target=run_bot, daemon=True).start()


def _recent_trades(n=8):
    rows = []
    try:
        if os.path.exists(LOG_PATH):
            with open(LOG_PATH, newline="") as f:
                r = csv.DictReader(f)
                for row in r:
                    rows.append(row)
    except Exception:
        pass
    return rows[-n:]


def _state():
    try:
        if os.path.exists(STATE_PATH):
            with open(STATE_PATH) as f:
                return json.load(f)
    except Exception:
        pass
    return {}


CSS = """
*{box-sizing:border-box;margin:0;padding:0}
html,body{margin:0;padding:0}
body{background:#070b14;color:#e5eaf5;font:16px/1.6 ui-sans-serif,-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;-webkit-font-smoothing:antialiased}
a{color:#67e8f9;text-decoration:none}
a:hover{text-decoration:underline}
.wrap{max-width:1180px;margin:0 auto;padding:0 24px}
header.site{background:rgba(7,11,20,.92);border-bottom:1px solid #182036;position:sticky;top:0;z-index:20;backdrop-filter:blur(8px)}
header.site .wrap{display:flex;align-items:center;justify-content:space-between;min-height:68px;padding-top:10px;padding-bottom:10px;gap:18px;flex-wrap:wrap;row-gap:8px}
.logo{display:flex;align-items:center;gap:11px;font-weight:800;color:#f8fafc;font-size:18px;letter-spacing:-.02em;font-family:ui-monospace,SFMono-Regular,Menlo,monospace}
.logo .mark{width:32px;height:32px;border-radius:8px;background:linear-gradient(135deg,#818cf8,#22d3ee);display:grid;place-items:center;color:#081018;font-weight:900;font-size:15px}
nav.main{display:flex;align-items:center;gap:20px;font-size:14px;flex-wrap:wrap;row-gap:8px;justify-content:flex-end}
nav.main a{color:#9aa9c4}nav.main a:hover,nav.main a.active{color:#fff;text-decoration:none}
.btn{display:inline-flex;align-items:center;justify-content:center;gap:8px;padding:11px 18px;border-radius:10px;font-weight:650;font-size:14px;border:1px solid transparent;cursor:pointer;transition:.15s;font-family:inherit}
.btn:hover{text-decoration:none;transform:translateY(-1px)}
.btn-primary{background:linear-gradient(135deg,#6366f1,#22d3ee);color:#06101a}
.btn-ghost{border-color:#26314b;color:#dbe6f7;background:#0c1322}
.hero{background:radial-gradient(1000px 480px at 78% -20%,rgba(34,211,238,.16),transparent),radial-gradient(700px 360px at 10% 10%,rgba(99,102,241,.20),transparent),#070b14;padding:82px 0 64px;position:relative}
.hero:after{content:"";position:absolute;inset:0;background-image:linear-gradient(#111a2d 1px,transparent 1px),linear-gradient(90deg,#111a2d 1px,transparent 1px);background-size:44px 44px;opacity:.35;pointer-events:none;mask-image:linear-gradient(to bottom,black,transparent)}
.hero .wrap{position:relative;z-index:1;display:grid;grid-template-columns:1.1fr .9fr;gap:48px;align-items:center}
.eyebrow{font-family:ui-monospace,monospace;font-size:12px;letter-spacing:.16em;text-transform:uppercase;color:#22d3ee;font-weight:700}
h1{font-size:clamp(34px,4.6vw,54px);line-height:1.06;letter-spacing:-.035em;margin:16px 0 18px;color:#fff}
h1 .accent{background:linear-gradient(135deg,#a5b4fc,#67e8f9);-webkit-background-clip:text;background-clip:text;color:transparent}
.lede{font-size:18px;color:#a9b8d4;max-width:620px;margin:0 0 30px}
.hero-actions{display:flex;gap:12px;flex-wrap:wrap}
.hero-note{font-size:13px;color:#6f7f9e;margin-top:16px;font-family:ui-monospace,monospace}
.console{background:#0a1120;border:1px solid #1d2942;border-radius:14px;overflow:hidden;box-shadow:0 30px 80px -40px rgba(34,211,238,.45)}
.console .bar{display:flex;gap:6px;padding:11px 14px;border-bottom:1px solid #1a2540;background:#0c1526}
.console .dot{width:9px;height:9px;border-radius:50%;background:#334155}
.console .dot.on{background:#22d3ee}
.console pre{margin:0;padding:18px;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12.5px;line-height:1.7;color:#9fb3d4;white-space:pre-wrap}
.console .k{color:#a5b4fc}.console .v{color:#67e8f9}.console .g{color:#6ee7b7}.console .r{color:#fca5a5}
.section{padding:58px 0}
.section.alt{background:#0a1120;border-top:1px solid #16203a;border-bottom:1px solid #16203a}
.section h2{font-size:27px;letter-spacing:-.02em;margin:0 0 8px;color:#f1f5f9}
.section .sub{color:#8b9bb8;margin:0 0 26px;font-size:15.5px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(250px,1fr));gap:16px}
.card{background:#0b1424;border:1px solid #1a2740;border-radius:14px;padding:22px}
.card .icon{width:38px;height:38px;border-radius:10px;background:#122036;display:grid;place-items:center;color:#67e8f9;font-family:ui-monospace,monospace;font-weight:800;margin-bottom:13px}
.card h3{margin:0 0 8px;font-size:16px;color:#f1f5f9}
.card p{margin:0;color:#8b9bb8;font-size:14.5px}
.panel{background:#0b1424;border:1px solid #1a2740;border-radius:14px;padding:22px;margin-bottom:18px;min-width:0}
.panel h2{margin:0 0 4px;font-size:18px;color:#f1f5f9}
.panel p.hint{margin:0 0 16px;color:#8b9bb8;font-size:13.5px}
.grid-stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:12px;margin-bottom:18px}
.stat{background:#0b1424;border:1px solid #1a2740;border-radius:12px;padding:15px 17px}
.stat .n{font-size:27px;font-weight:850;line-height:1.1;letter-spacing:-.02em;color:#f8fafc;font-family:ui-monospace,monospace}
.stat .l{font-size:11px;text-transform:uppercase;letter-spacing:.09em;color:#8b9bb8;margin-top:5px;font-weight:700}
table.data{width:100%;border-collapse:collapse;font-size:14px}
table.data th{text-align:left;font-size:11px;text-transform:uppercase;letter-spacing:.07em;color:#8b9bb8;padding:9px 10px;border-bottom:1px solid #1a2740}
table.data td{padding:11px 10px;border-bottom:1px solid #131d31;color:#c9d6ea;vertical-align:top}
table.data tr:hover td{background:#0a1322}
.badge{display:inline-block;padding:2px 9px;border-radius:999px;background:#122036;color:#67e8f9;font-size:11px;font-weight:800;letter-spacing:.04em;text-transform:uppercase;font-family:ui-monospace,monospace}
.pill{display:inline-block;padding:2px 9px;border-radius:999px;font-size:11px;font-weight:800;letter-spacing:.03em;text-transform:uppercase;font-family:ui-monospace,monospace}
.pill-active{background:#0c2a1e;color:#6ee7b7}
.pill-degraded{background:#2a1f08;color:#f5d48a}
.pill-disabled,.pill-revoked{background:#2a0f12;color:#fca5a5}
footer.site{background:#070b14;border-top:1px solid #16203a;color:#6f7f9e;padding:32px 0;font-size:13.5px}
footer.site .wrap{display:flex;justify-content:space-between;gap:16px;flex-wrap:wrap}
@media(max-width:840px){.hero .wrap{grid-template-columns:minmax(0,1fr)}nav.main{width:100%;justify-content:flex-start;gap:12px;font-size:13px;flex-wrap:nowrap;overflow-x:auto;padding-bottom:2px}nav.main a{flex:0 0 auto}header.site .wrap{row-gap:6px}.section{padding:40px 0}}
@media(max-width:560px){.wrap{padding:0 16px}.grid-stats{grid-template-columns:repeat(2,minmax(0,1fr))}.panel{padding:16px}h1{font-size:30px}.hero{padding:46px 0 36px}.stat .n{font-size:23px}}
"""

def _landing(status):
    running = status.get("running")
    started = status.get("started_at")
    uptime = ""
    if started:
        secs = int(time.time() - started)
        uptime = f"{secs // 3600}h {(secs % 3600) // 60}m {secs % 60}s"
    trades = _recent_trades()
    state = _state()
    pos = state.get("position") or {}
    risk = state.get("risk") or {}
    trade_rows = ""
    for t in trades:
        trade_rows += ("<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
            t.get("timestamp", ""), t.get("action", ""), t.get("price", ""), t.get("qty", ""), t.get("pnl", "")))
    if not trade_rows:
        trade_rows = "<tr><td colspan=5 class=muted>No trades yet. The bot is warming up.</td></tr>"
    status_pill = '<span class="pill pill-active">Running</span>' if running else '<span class="pill pill-disabled">Stopped</span>'
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Paper Trading Bot — 4 Strategies, Risk Guards</title>
<style>{CSS}</style>
</head>
<body>
<header class="site">
  <div class="wrap">
    <div class="logo"><span class="mark">TB</span>Paper Trading Bot</div>
    <nav class="main">
      <a href="#features">Features</a>
      <a href="#strategies">Strategies</a>
      <a href="#risk">Risk guards</a>
      <a href="#dashboard">Live dashboard</a>
      <a href="https://github.com/Njau7877/trading-bot" target="_blank" rel="noopener">GitHub</a>
    </nav>
  </div>
</header>

<section class="hero">
  <div class="wrap">
    <div>
      <div class="eyebrow">Paper mode only · No real orders</div>
      <h1>A trading bot that <span class="accent">stops itself</span> before you do.</h1>
      <p class="lede">Four strategy playbooks, multi-timeframe filtering, position management with partial profits and trailing stops, and hard daily, weekly and monthly loss limits. Full Python source, tests, backtester and risk-of-ruin calculator.</p>
      <div class="hero-actions">
        <a class="btn btn-primary" href="https://github.com/Njau7877/trading-bot" target="_blank" rel="noopener">View source on GitHub</a>
        <a class="btn btn-ghost" href="#dashboard">See live dashboard</a>
      </div>
      <p class="hero-note">stdlib only · no paid APIs · paper mode fixed on</p>
    </div>
    <div class="console">
      <div class="bar"><span class="dot on"></span><span class="dot"></span><span class="dot"></span></div>
      <pre><span class="k">symbol</span>     <span class="v">{status['symbol']}</span>
<span class="k">timeframe</span>  <span class="v">{status['timeframe']}</span>
<span class="k">strategy</span>   <span class="v">{status['strategy']}</span>
<span class="k">balance</span>    <span class="v">${status['balance']:,.2f}</span>
<span class="k">mode</span>       <span class="g">PAPER (no real orders)</span>
<span class="k">status</span>     {status_pill}
<span class="k">uptime</span>     <span class="v">{uptime or "starting..."}</span></pre>
    </div>
  </div>
</section>

<section class="section" id="features">
  <div class="wrap">
    <h2>What it does</h2>
    <p class="sub">Everything runs on public market data. No broker account is needed to run it.</p>
    <div class="cards">
      <div class="card"><div class="icon">4</div><h3>Four strategies</h3><p>Trend pullback, range breakout, breakout retest, mean reversion. Each has its own entry, stop and target rules.</p></div>
      <div class="card"><div class="icon">TF</div><h3>Multi-timeframe filter</h3><p>A higher timeframe sets direction. Trades only go with the bigger trend.</p></div>
      <div class="card"><div class="icon">PM</div><h3>Position management</h3><p>Partial profit at 1R, breakeven stop, then a trailing stop. Locks in gains while letting winners run.</p></div>
      <div class="card"><div class="icon">RG</div><h3>Risk guards</h3><p>Daily 3R, weekly 6R, monthly 10R. Plus runaway-order and API-error guards.</p></div>
      <div class="card"><div class="icon">BT</div><h3>Backtester</h3><p>Replay history with fees, partials and the higher-timeframe filter. See results before risking money.</p></div>
      <div class="card"><div class="icon">RR</div><h3>Risk of ruin</h3><p>Monte Carlo calculator for drawdown probability at a given win rate and risk per trade.</p></div>
    </div>
  </div>
</section>

<section class="section alt" id="strategies">
  <div class="wrap">
    <h2>Strategies</h2>
    <p class="sub">Pick one with the --strategy flag. Default is trend_pullback.</p>
    <div class="cards">
      <div class="card"><h3>trend_pullback</h3><p>Trade pullbacks in a trending market. Higher timeframe sets direction.</p></div>
      <div class="card"><h3>range_breakout</h3><p>Trade the break of a tight range. Waits for volume confirmation.</p></div>
      <div class="card"><h3>breakout_retest</h3><p>Wait for a breakout, then enter on the retest of the broken level.</p></div>
      <div class="card"><h3>mean_reversion</h3><p>Fade extremes back to the mean. Best in sideways markets.</p></div>
    </div>
  </div>
</section>

<section class="section" id="risk">
  <div class="wrap">
    <h2>Risk guards</h2>
    <p class="sub">Hard limits that stop trading when losses pile up.</p>
    <div class="grid-stats">
      <div class="stat"><div class="n">3R</div><div class="l">Daily loss limit</div></div>
      <div class="stat"><div class="n">6R</div><div class="l">Weekly loss limit</div></div>
      <div class="stat"><div class="n">10R</div><div class="l">Monthly loss limit</div></div>
      <div class="stat"><div class="n">1%</div><div class="l">Risk per trade</div></div>
    </div>
    <p class="muted">When a limit is hit, the bot stops placing new trades until the next period. Runaway-order and API-error guards add extra protection.</p>
  </div>
</section>

<section class="section alt" id="dashboard">
  <div class="wrap">
    <h2>Live dashboard</h2>
    <p class="sub">Paper bot status and recent trades. Refreshes on reload.</p>
    <div class="panel">
      <h2>Status</h2>
      <p class="hint">Symbol {status['symbol']} · {status['timeframe']} · {status['strategy']}</p>
      <div class="grid-stats">
        <div class="stat"><div class="n">{status_pill}</div><div class="l">Bot</div></div>
        <div class="stat"><div class="n">${status['balance']:,.2f}</div><div class="l">Balance</div></div>
        <div class="stat"><div class="n">{len(trades)}</div><div class="l">Recent trades</div></div>
        <div class="stat"><div class="n">{uptime or "starting"}</div><div class="l">Uptime</div></div>
      </div>
    </div>
    <div class="panel">
      <h2>Recent trades</h2>
      <p class="hint">Last entries from the paper log.</p>
      <div class="table-wrap">
        <table class="data">
          <thead><tr><th>Time</th><th>Action</th><th>Price</th><th>Qty</th><th>PnL</th></tr></thead>
          <tbody>{trade_rows}</tbody>
        </table>
      </div>
    </div>
    <div class="panel">
      <h2>Position</h2>
      <p class="hint">Current open position from paper state.</p>
      <pre class="mono">{json.dumps(pos, indent=2) if pos else "No open position."}</pre>
    </div>
  </div>
</section>

<footer class="site">
  <div class="wrap">
    <div>Paper Trading Bot · paper mode only · no real orders</div>
    <div><a href="https://github.com/Njau7877/trading-bot">GitHub</a></div>
  </div>
</footer>
</body>
</html>"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self._deal("GET")

    def do_POST(self):
        self._deal("POST")

    def _deal(self, method):
        from urllib.parse import urlsplit
        path = urlsplit(self.path).path
        if path == "/healthz":
            body = json.dumps({"status": "ok"}).encode()
            self._send(200, body, "application/json")
            return
        if path == "/readyz":
            body = json.dumps({"ready": True}).encode()
            self._send(200, body, "application/json")
            return
        if path == "/version":
            body = json.dumps({"service": "trading-bot", "version": "1.0.0"}).encode()
            self._send(200, body, "application/json")
            return
        if path == "/api/status":
            body = json.dumps({
                "running": STATUS.get("running"),
                "symbol": STATUS.get("symbol"),
                "timeframe": STATUS.get("timeframe"),
                "strategy": STATUS.get("strategy"),
                "balance": STATUS.get("balance"),
                "started_at": STATUS.get("started_at"),
                "trades": len(_recent_trades(1000)),
            }).encode()
            self._send(200, body, "application/json")
            return
        # default: landing
        html = _landing(STATUS)
        self._send(200, html.encode(), "text/html; charset=utf-8")

    def _send(self, status, body, ctype):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def main():
    port = int(os.getenv("PORT", "10000"))
    httpd = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    print(f"trading-bot listening on 0.0.0.0:{port}", flush=True)
    httpd.serve_forever()


if __name__ == "__main__":
    main()
