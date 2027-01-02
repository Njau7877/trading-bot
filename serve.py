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

BOT = {"instance": None}
_START_MARKET = os.getenv("MARKET", "crypto")
if _START_MARKET not in bot.MARKETS:
    _START_MARKET = "crypto"
_START_SYMBOL = os.getenv("SYMBOL") or bot.MARKET_SYMBOLS[_START_MARKET][0]
_START_STRATEGY = os.getenv("STRATEGY", "trend_pullback")
if _START_STRATEGY not in bot.STRATEGY_CHOICES:
    _START_STRATEGY = "trend_pullback"
STATUS = {
    "started_at": None,
    "running": False,
    "market": _START_MARKET,
    "symbol": _START_SYMBOL,
    "timeframe": os.getenv("TIMEFRAME", "1h"),
    "strategy": _START_STRATEGY,
    "expiry": int(os.getenv("BINARY_EXPIRY", "1")),
    "payout": float(os.getenv("BINARY_PAYOUT", "0.85")),
    "balance": float(os.getenv("BALANCE", "1000")),
    "last_run": None,
    "trades": 0,
    "errors": 0,
    "live_mode": False,
}
LOG_PATH = "/tmp/bot_log.csv"
STATE_PATH = "/tmp/paper_state.json"
LIVE = {"data": {}, "error": "", "updated_at": 0.0}

APP_JS = r"""
async function j(url,opts){const r=await fetch(url,opts);return r.json();}
function val(id){const e=document.getElementById(id);return e?e.value.trim():'';}
async function refreshStatus(){
  try{
    const d=await j('/api/status');
    const ts=document.getElementById('tradeStatus');
    if(ts){
      let txt='No open position. Balance '+d.balance;
      if(d.binary_contract){txt='Open binary contract:\n'+JSON.stringify(d.binary_contract,null,2);}
      else if(d.position){txt='Open position:\n'+JSON.stringify(d.position,null,2);}
      if(d.regime){txt+='\nRegime: '+d.regime+' | Wins '+d.wins+' | Losses '+d.losses+' | Closed '+d.closed_trades;}
      ts.textContent=txt;
    }
  }catch(e){}
}
const openTradeBtn=document.getElementById('openTrade');
if(openTradeBtn){openTradeBtn.addEventListener('click',async()=>{
  const data={side:val('mSide'),price:val('mPrice')||null,stop:val('mStop')||null,target:val('mTarget')||null,qty:val('mQty')||null};
  const r=await j('/api/open_trade',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
  alert(r.ok?'Trade opened':'Error: '+(r.error||''));
  refreshStatus();
});}
const closeTradeBtn=document.getElementById('closeTrade');
if(closeTradeBtn){closeTradeBtn.addEventListener('click',async()=>{
  const price=val('mPrice');
  const r=await j('/api/close_trade',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({price:price||null})});
  alert(r.ok?'Closed PnL '+r.pnl+' R '+r.r:'Error: '+(r.error||''));
  refreshStatus();
});}
const updateTradeBtn=document.getElementById('updateTrade');
if(updateTradeBtn){updateTradeBtn.addEventListener('click',async()=>{
  const data={stop:val('mStop')||null,target:val('mTarget')||null};
  const r=await j('/api/update_trade',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
  alert(r.ok?'Updated':'Error: '+(r.error||''));
  refreshStatus();
});}
const runCycleBtn=document.getElementById('runCycle');
if(runCycleBtn){runCycleBtn.addEventListener('click',async()=>{
  const r=await j('/api/run_cycle',{method:'POST'});
  alert(r.ok?'Cycle done':'Error: '+(r.error||''));
  refreshStatus();
});}
window.chooseStrategy=async function(name){
  const sel=document.getElementById('strategySelect');
  if(sel)sel.value=name;
  const cs=document.getElementById('cfgStrategy');
  if(cs)cs.value=name;
  await applyStrategy(name);
};
async function applyStrategy(name){
  const r=await j('/api/set_strategy',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({strategy:name})});
  const st=document.getElementById('strategyStatus');
  if(st)st.textContent=r.ok?'Active: '+r.strategy:'Error: '+(r.error||'');
  const cs=document.getElementById('cfgStrategy');
  if(cs&&r.ok)cs.value=r.strategy;
}
const setStrategyBtn=document.getElementById('setStrategy');
if(setStrategyBtn){setStrategyBtn.addEventListener('click',async()=>{
  const name=val('strategySelect');
  await applyStrategy(name);
});}
function fillSymbols(market){
  const list=document.getElementById('symbolList');
  const arr=(window.MARKET_SYMBOLS||{})[market]||[];
  if(list)list.innerHTML=arr.map(function(s){return '<option value="'+s+'">';}).join('');
}
const cfgMarket=document.getElementById('cfgMarket');
if(cfgMarket){cfgMarket.addEventListener('change',function(){
  const cur=val('cfgSymbol');
  const arr=(window.MARKET_SYMBOLS||{})[cfgMarket.value]||[];
  fillSymbols(cfgMarket.value);
  if(arr.length && arr.indexOf(cur)===-1){const inp=document.getElementById('cfgSymbol');if(inp)inp.value=arr[0];}
});}
const applyConfigBtn=document.getElementById('applyConfig');
if(applyConfigBtn){applyConfigBtn.addEventListener('click',async()=>{
  const data={market:val('cfgMarket'),symbol:val('cfgSymbol'),timeframe:val('cfgTimeframe'),strategy:val('cfgStrategy'),expiry:val('cfgExpiry'),payout:val('cfgPayout')};
  const r=await j('/api/set_config',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
  const st=document.getElementById('configStatus');
  if(st)st.textContent=r.ok?'Saved: '+r.config.market+' '+r.config.symbol+' '+r.config.timeframe+' '+r.config.strategy:'Error: '+(r.error||'');
  if(r.ok){const ss=document.getElementById('strategySelect');if(ss)ss.value=r.config.strategy;refreshStatus();}
});}
const scanBtn=document.getElementById('scanSignals');
if(scanBtn){scanBtn.addEventListener('click',async()=>{
  const pre=document.getElementById('scanResult');
  if(pre){pre.style.display='block';pre.textContent='Scanning...';}
  const r=await j('/api/signals');
  if(!pre)return;
  if(!r.ok){pre.textContent='Error: '+(r.error||'');return;}
  const lines=[];
  lines.push(r.market.toUpperCase()+' '+r.symbol+' '+r.timeframe+' | price '+r.price+' | regime '+r.regime+' | ADX '+r.adx+' | RSI '+r.rsi+' | candles '+(r.source||'n/a'));
  if(r.demand){lines.push('Market demand '+r.demand.score+'/100 ('+r.demand.label+') | buyers '+r.demand.buy_pressure+'% | volume x'+r.demand.volume_ratio+' | momentum '+r.demand.momentum_pct+'%');}
  if(r.htf){lines.push('Higher timeframe: '+r.htf);}
  r.signals.forEach(function(s){lines.push(s.strategy+': '+s.side+' | score '+(s.score!==undefined?s.score+' ('+s.grade+')':'-')+' - '+s.reason);});
  lines.push('AUTO BEST: '+r.best.picked+' '+r.best.side+' | score '+r.best.score+' ('+r.best.grade+') - '+r.best.reason);
  pre.textContent=lines.join('\n');
});}
const scanMarketBtn=document.getElementById('scanMarket');
if(scanMarketBtn){scanMarketBtn.addEventListener('click',async()=>{
  const box=document.getElementById('scanMarketResult');
  if(box){box.style.display='block';box.textContent='Scanning every symbol in this market...';}
  const r=await j('/api/scanner');
  if(!box)return;
  if(!r.ok){box.textContent='Error: '+(r.error||'');return;}
  const lines=['MARKET SCAN '+r.market.toUpperCase()+' '+r.timeframe+' at '+r.time];
  r.items.forEach(function(it,i){
    const setup=it.side==='none'?'no setup':it.side.toUpperCase()+' '+it.strategy;
    lines.push((i+1)+'. '+it.symbol+' '+setup+' | score '+it.score+' ('+it.grade+') | price '+it.price+' | change '+it.change_pct+'% | '+it.regime+' | demand '+it.demand.score+' ('+it.demand.label+') | candles '+(it.source||'n/a'));
  });
  if(r.errors&&r.errors.length){lines.push('Some feeds failed: '+r.errors.join(' | '));}
  box.textContent=lines.join('\n');
});}
function setTxt(id,v){const e=document.getElementById(id);if(e)e.textContent=v;}
async function refreshLive(){
  try{
    const d=await j('/api/live');
    if(!d.ok||!d.quote){setTxt('liveStatus','Live feed error: '+(d.error||'unknown'));return;}
    const q=d.quote;
    setTxt('livePrice',q.price);
    setTxt('liveChange',(q.change_pct>=0?'+':'')+q.change_pct+'%');
    setTxt('liveDemand',d.demand&&d.demand.score!==undefined?d.demand.score+' '+d.demand.label:'--');
    const lines=[];
    lines.push(d.market.toUpperCase()+' '+d.symbol+' '+d.timeframe+' | live '+q.price+' | '+(q.change_pct>=0?'+':'')+q.change_pct+'% | source '+q.source);
    if(q.bid!==null&&q.bid!==undefined){lines.push('Bid '+q.bid+' | Ask '+q.ask+' | high '+q.high+' | low '+q.low);}
    const p=d.position;
    if(p){lines.push('Open '+p.side.toUpperCase()+' entry '+p.entry+' @ '+p.price+' | P&L '+p.pnl+' ('+p.r+'R) | stop '+p.stop+' ('+p.stop_distance_pct+'% away) | target '+p.target+' ('+p.target_distance_pct+'% away)');setTxt('livePnl',(p.pnl>=0?'+':'')+p.pnl);}
    else{setTxt('livePnl','--');lines.push('No open position.');}
    if(d.demand&&d.demand.score!==undefined){lines.push('Market demand '+d.demand.score+'/100 ('+d.demand.label+') | buyers '+d.demand.buy_pressure+'% | volume x'+d.demand.volume_ratio+' | momentum '+d.demand.momentum_pct+'%');}
    if(d.binary_contract){const c=d.binary_contract;lines.push('Binary '+c.side.toUpperCase()+' entry '+c.entry+' | now '+c.outcome+' | '+(c.winning?'WINNING':'NOT WINNING')+' | settle in '+c.seconds_left+'s');}
    const ev=d.events||{};
    if(ev.closed){lines.push('Live close: '+ev.closed.kind+' | P&L '+ev.closed.pnl+' | R '+ev.closed.r);}
    if(ev.settled){lines.push('Binary settled: '+ev.settled.result+' | P&L '+ev.settled.pnl);}
    if(d.realtime_error){lines.push('Realtime note: '+d.realtime_error);}
    setTxt('liveStatus',lines.join('\n'));
  }catch(e){}
}
setInterval(refreshStatus,5000);
refreshStatus();
setInterval(refreshLive,3000);
refreshLive();
"""


def run_bot():
    market = os.getenv("MARKET", "crypto")
    if market not in bot.MARKETS:
        market = "crypto"
    strategy = os.getenv("STRATEGY", "trend_pullback")
    if strategy not in bot.STRATEGY_CHOICES:
        strategy = "trend_pullback"
    symbol = os.getenv("SYMBOL") or bot.MARKET_SYMBOLS[market][0]
    timeframe = os.getenv("TIMEFRAME", "1h")
    if timeframe not in bot.TIMEFRAME_MS:
        timeframe = "1h"
    source = os.getenv("SOURCE", "auto")
    if source not in ("auto", "yahoo", "binance", "coinbase", "ccxt"):
        source = "auto"
    expiry = max(1, min(int(os.getenv("BINARY_EXPIRY", "1")), 100))
    payout = max(0.01, min(float(os.getenv("BINARY_PAYOUT", "0.85")), 5.0))
    no_htf = os.getenv("NO_HTF", "false").lower() in ("1", "true", "yes")
    args = argparse.Namespace(
        market=market,
        symbol=symbol,
        timeframe=timeframe,
        limit=200,
        balance=float(os.getenv("BALANCE", "1000")),
        source=source,
        csv="",
        htf_csv="",
        htf_timeframe="",
        no_htf=no_htf,
        expiry=expiry,
        payout=payout,
        state=STATE_PATH,
        log=LOG_PATH,
        strategy=strategy,
        once=False,
        loop=True,
        interval=60,
    )
    args.limit = max(50, min(args.limit, 1000))
    args.interval = max(10, args.interval)
    STATUS["started_at"] = time.time()
    STATUS["running"] = True
    STATUS["market"] = args.market
    STATUS["symbol"] = args.symbol
    STATUS["timeframe"] = args.timeframe
    STATUS["strategy"] = args.strategy
    STATUS["expiry"] = args.expiry
    STATUS["payout"] = args.payout
    STATUS["balance"] = args.balance
    try:
        b = bot.Bot(args)
        BOT["instance"] = b
        STATUS["live_mode"] = getattr(b, "live_mode", False)
        b.run()
    except Exception as exc:
        STATUS["running"] = False
        STATUS["last_error"] = str(exc)


threading.Thread(target=run_bot, daemon=True).start()


def realtime_loop():
    interval = max(2, int(os.getenv("REALTIME_SECONDS", "5")))
    while True:
        b = BOT["instance"]
        if b is not None:
            try:
                data = b.realtime_tick()
                LIVE["data"] = data or {}
                LIVE["error"] = ""
                LIVE["updated_at"] = time.time()
            except SystemExit:
                LIVE["error"] = "bot stopped by a risk guard"
                return
            except Exception as exc:
                LIVE["error"] = str(exc)[:200]
        time.sleep(interval)


threading.Thread(target=realtime_loop, daemon=True).start()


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
select,input{background:#0a1322;border:1px solid #26314b;border-radius:8px;color:#e5eaf5;padding:9px 10px;font:inherit;width:100%}
label{display:block;color:#8b9bb8;font-size:12px;margin-bottom:4px}
.mono{white-space:pre-wrap;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;background:#070d18;border:1px solid #1a2740;border-radius:10px;padding:12px;font-size:12.5px;color:#9fb3d4;overflow:auto}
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
.pricing{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:14px}
.plan{background:#0b1424;border:1px solid #1a2740;border-radius:14px;padding:18px}
.plan.featured{border-color:#22d3ee}
.plan .name{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:#8b9bb8;font-weight:700}
.plan .price{font-size:28px;font-weight:850;letter-spacing:-.02em;color:#f8fafc;margin:6px 0 4px}
.plan .price span{font-size:13px;font-weight:500;color:#8b9bb8}
.plan p{font-size:13.5px;color:#a9b8d4;margin:6px 0 0}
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
            t.get("time", ""), t.get("event", ""), t.get("price", ""), t.get("qty", ""), t.get("r", "")))
    if not trade_rows:
        trade_rows = "<tr><td colspan=5 class=muted>No trades yet. The bot is warming up.</td></tr>"
    status_pill = '<span class="pill pill-active">Running</span>' if running else '<span class="pill pill-disabled">Stopped</span>'
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Paper Trading Bot — Crypto, Forex, Binary · Risk Guards</title>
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
      <a href="#pricing">Pricing</a>
      <a href="#dashboard">Live dashboard</a>
    </nav>
  </div>
</header>

<section class="hero">
  <div class="wrap">
    <div>
      <div class="eyebrow">Paper mode only · Crypto · Forex · Binary</div>
      <h1>A trading bot that <span class="accent">stops itself</span> before you do.</h1>
      <p class="lede">Crypto, forex and binary paper modes. Real-time prices, market demand, a market scanner, scored setups, long and short sides, an auto strategy picker, multi-timeframe filtering, ATR stops, partial profits, trailing stops, and hard loss limits. All in one bot.</p>
      <div class="hero-actions">
        <a class="btn btn-primary" href="#dashboard">Open live dashboard</a>
        <a class="btn btn-ghost" href="#strategies">Choose a strategy</a>
      </div>
      <p class="hero-note">paper mode fixed on · public data feeds · no broker account needed</p>
    </div>
    <div class="console">
      <div class="bar"><span class="dot on"></span><span class="dot"></span><span class="dot"></span></div>
      <pre><span class="k">market</span>     <span class="v">{status.get('market', 'crypto')}</span>
<span class="k">symbol</span>     <span class="v">{status['symbol']}</span>
<span class="k">timeframe</span>  <span class="v">{status['timeframe']}</span>
<span class="k">strategy</span>   <span class="v">{status['strategy']}</span>
<span class="k">balance</span>    <span class="v">${status['balance']:,.2f}</span>
<span class="k">feeds</span>      <span class="v">Swissquote · Binance · Yahoo · Coinbase · Frankfurter</span>
<span class="k">mode</span>       <span class="g">{'LIVE (testnet)' if status.get('live_mode') else 'PAPER (no real orders)'}</span>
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
      <div class="card"><div class="icon">3</div><h3>Three markets</h3><p>Crypto, forex and binary paper modes. Pick the market and symbol in the dashboard.</p></div>
      <div class="card"><div class="icon">4+</div><h3>Four strategies plus Auto</h3><p>Trend pullback, range breakout, breakout retest, mean reversion. Auto picks the setup that fits the market regime. Long and short sides.</p></div>
      <div class="card"><div class="icon">TF</div><h3>Multi-timeframe filter</h3><p>A higher timeframe sets direction. Trades only go with the bigger trend.</p></div>
      <div class="card"><div class="icon">PM</div><h3>Position management</h3><p>ATR-based stops, partial profit at 1R, breakeven stop, then a trailing stop. Locks in gains while letting winners run.</p></div>
      <div class="card"><div class="icon">RG</div><h3>Risk guards</h3><p>Daily 3R, weekly 6R, monthly 10R. Plus runaway-order and API-error guards.</p></div>
      <div class="card"><div class="icon">IX</div><h3>Rich indicators</h3><p>EMA 20/50, RSI, ATR, Bollinger Bands, MACD, Stochastic, ADX and volume context.</p></div>
      <div class="card"><div class="icon">RT</div><h3>Real-time quotes</h3><p>Live price, bid and ask from Swissquote, Binance, Yahoo, Coinbase and gold-api. Updates every few seconds.</p></div>
      <div class="card"><div class="icon">DF</div><h3>Data feeds</h3><p>Swissquote for forex and gold quotes. Binance and Coinbase for crypto. Yahoo for intraday forex candles. Coinbase PAXG as a gold proxy. Frankfurter daily as a fallback.</p></div>
      <div class="card"><div class="icon">MD</div><h3>Market demand</h3><p>Buyer and seller pressure from price action and volume. Every setup gets a 0 to 100 score and a grade.</p></div>
      <div class="card"><div class="icon">SC</div><h3>Market scanner</h3><p>Scans every symbol in the market in parallel and ranks the strongest setup. Shows the candle feed used for each symbol.</p></div>
    </div>
  </div>
</section>

<section class="section alt" id="strategies">
  <div class="wrap">
    <h2>Strategies</h2>
    <p class="sub">Click a strategy card or pick one from the list. Active: <b>{status['strategy']}</b></p>
    <div class="panel">
      <h2>Choose a strategy</h2>
      <p class="hint">The bot uses this strategy on its next cycle.</p>
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
        <select id="strategySelect" style="max-width:280px">
          <option value="trend_pullback" {'selected' if status['strategy'] == 'trend_pullback' else ''}>trend_pullback</option>
          <option value="range_breakout" {'selected' if status['strategy'] == 'range_breakout' else ''}>range_breakout</option>
          <option value="breakout_retest" {'selected' if status['strategy'] == 'breakout_retest' else ''}>breakout_retest</option>
          <option value="mean_reversion" {'selected' if status['strategy'] == 'mean_reversion' else ''}>mean_reversion</option>
          <option value="auto" {'selected' if status['strategy'] == 'auto' else ''}>auto (pick best setup)</option>
        </select>
        <button type="button" id="setStrategy" class="btn btn-primary">Use strategy</button>
        <span id="strategyStatus" style="color:#8b9bb8;font-size:13px"></span>
      </div>
    </div>
    <div class="cards">
      <div class="card" style="cursor:pointer" onclick="chooseStrategy('trend_pullback')"><h3>trend_pullback</h3><p>Trade pullbacks in a trending market. Higher timeframe sets direction.</p></div>
      <div class="card" style="cursor:pointer" onclick="chooseStrategy('range_breakout')"><h3>range_breakout</h3><p>Trade the break of a tight range. Waits for volume confirmation.</p></div>
      <div class="card" style="cursor:pointer" onclick="chooseStrategy('breakout_retest')"><h3>breakout_retest</h3><p>Wait for a breakout, then enter on the retest of the broken level.</p></div>
      <div class="card" style="cursor:pointer" onclick="chooseStrategy('mean_reversion')"><h3>mean_reversion</h3><p>Fade extremes back to the mean. Best in sideways markets.</p></div>
      <div class="card" style="cursor:pointer;border-color:#22d3ee" onclick="chooseStrategy('auto')"><h3>auto</h3><p>Scans all four strategies and picks the best setup for the current market regime. Long or short.</p></div>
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
    <p class="sub">Paper bot status, live market, scanner, setup and recent trades. Live data refreshes every few seconds.</p>
    <div class="panel" id="live-market">
      <h2>Live market</h2>
      <p class="hint">Real-time price, bid and ask, market demand and open trade P&amp;L. Shows the candle feed source. Refreshes every 3 seconds. Paper mode only.</p>
      <div class="grid-stats">
        <div class="stat"><div class="n" id="livePrice">--</div><div class="l">Live price</div></div>
        <div class="stat"><div class="n" id="liveChange">--</div><div class="l">Change</div></div>
        <div class="stat"><div class="n" id="livePnl">--</div><div class="l">Open P&amp;L</div></div>
        <div class="stat"><div class="n" id="liveDemand">--</div><div class="l">Market demand</div></div>
      </div>
      <pre class="mono" id="liveStatus">Loading live market...</pre>
    </div>
    <div class="panel" id="bot-config">
      <h2>Bot setup</h2>
      <p class="hint">Choose market, symbol, timeframe and strategy. Binary mode uses expiry candles and payout. Paper mode only.</p>
      <div class="grid-stats" style="margin-bottom:12px">
        <div><label>Market</label><select id="cfgMarket">
          <option value="crypto" {'selected' if status.get('market') == 'crypto' else ''}>Crypto</option>
          <option value="forex" {'selected' if status.get('market') == 'forex' else ''}>Forex</option>
          <option value="binary" {'selected' if status.get('market') == 'binary' else ''}>Binary (paper)</option>
        </select></div>
        <div><label>Symbol</label><input id="cfgSymbol" list="symbolList" value="{status['symbol']}"><datalist id="symbolList">{''.join('<option value="' + s + '">' for s in bot.MARKET_SYMBOLS.get(status.get('market', 'crypto'), []))}</datalist></div>
        <div><label>Timeframe</label><select id="cfgTimeframe">
          <option value="1m" {'selected' if status['timeframe'] == '1m' else ''}>1m</option>
          <option value="5m" {'selected' if status['timeframe'] == '5m' else ''}>5m</option>
          <option value="15m" {'selected' if status['timeframe'] == '15m' else ''}>15m</option>
          <option value="30m" {'selected' if status['timeframe'] == '30m' else ''}>30m</option>
          <option value="1h" {'selected' if status['timeframe'] == '1h' else ''}>1h</option>
          <option value="2h" {'selected' if status['timeframe'] == '2h' else ''}>2h</option>
          <option value="4h" {'selected' if status['timeframe'] == '4h' else ''}>4h</option>
          <option value="1d" {'selected' if status['timeframe'] == '1d' else ''}>1d</option>
        </select></div>
        <div><label>Strategy</label><select id="cfgStrategy">
          <option value="trend_pullback" {'selected' if status['strategy'] == 'trend_pullback' else ''}>trend_pullback</option>
          <option value="range_breakout" {'selected' if status['strategy'] == 'range_breakout' else ''}>range_breakout</option>
          <option value="breakout_retest" {'selected' if status['strategy'] == 'breakout_retest' else ''}>breakout_retest</option>
          <option value="mean_reversion" {'selected' if status['strategy'] == 'mean_reversion' else ''}>mean_reversion</option>
          <option value="auto" {'selected' if status['strategy'] == 'auto' else ''}>auto (best setup)</option>
        </select></div>
        <div><label>Binary expiry (candles)</label><input id="cfgExpiry" type="number" min="1" max="100" value="{status.get('expiry', 1)}"></div>
        <div><label>Binary payout (0.85 = 85%)</label><input id="cfgPayout" type="number" step="0.01" value="{status.get('payout', 0.85)}"></div>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
        <button type="button" class="btn btn-primary" id="applyConfig">Apply settings</button>
        <button type="button" class="btn btn-ghost" id="scanSignals">Scan all strategies</button>
        <span id="configStatus" style="color:#8b9bb8;font-size:13px"></span>
      </div>
      <pre class="mono" id="scanResult" style="margin-top:12px;display:none"></pre>
    </div>
    <div class="panel">
      <h2>Market scanner</h2>
      <p class="hint">Scans every symbol in this market and ranks the strongest setup by a 0 to 100 confluence score.</p>
      <button type="button" class="btn btn-primary" id="scanMarket">Scan market</button>
      <pre class="mono" id="scanMarketResult" style="margin-top:12px;display:none"></pre>
    </div>
    <div class="panel">
      <h2>Status</h2>
      <p class="hint">{(status.get('market') or 'crypto').upper()} · {status['symbol']} · {status['timeframe']} · {status['strategy']}</p>
      <div class="grid-stats">
        <div class="stat"><div class="n">{status_pill}</div><div class="l">Bot</div></div>
        <div class="stat"><div class="n">${status['balance']:,.2f}</div><div class="l">Balance</div></div>
        <div class="stat"><div class="n">{len(trades)}</div><div class="l">Recent trades</div></div>
        <div class="stat"><div class="n">{uptime or "starting"}</div><div class="l">Uptime</div></div>
      </div>
    </div>
    <div class="panel">
      <h2>Manual trade</h2>
      <p class="hint">Open, manage or close a paper trade by hand.</p>
      <div class="grid-stats" style="margin-bottom:12px">
        <div><label>Side</label><select id="mSide"><option value="long">Long / Higher</option><option value="short">Short / Lower</option></select></div>
        <div><label>Entry price</label><input id="mPrice" type="number" step="any" placeholder="last close"></div>
        <div><label>Stop</label><input id="mStop" type="number" step="any" placeholder="auto"></div>
        <div><label>Target</label><input id="mTarget" type="number" step="any" placeholder="auto"></div>
        <div><label>Qty</label><input id="mQty" type="number" step="any" placeholder="auto"></div>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <button class="btn btn-primary" id="openTrade">Open trade</button>
        <button class="btn btn-ghost" id="closeTrade">Close trade</button>
        <button class="btn btn-ghost" id="updateTrade">Update SL/TP</button>
        <button class="btn btn-ghost" id="runCycle">Run cycle</button>
      </div>
      <pre class="mono" id="tradeStatus" style="margin-top:12px">No open position.</pre>
    </div>
    <div class="panel">
      <h2>Recent trades</h2>
      <p class="hint">Last entries from the paper log.</p>
      <div class="table-wrap">
        <table class="data">
          <thead><tr><th>Time</th><th>Action</th><th>Price</th><th>Qty</th><th>R</th></tr></thead>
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

<section class="section" id="pricing">
  <div class="wrap">
    <h2>Plans and pricing</h2>
    <p class="sub">Prices in US dollars per month. Paper mode is the default on every plan. No live trading and no profit claims. Online billing is not connected yet.</p>
    <div class="pricing">
      <div class="plan"><div class="name">Free</div><div class="price">$0</div><p>Paper mode only. No real orders.</p></div>
      <div class="plan featured"><div class="name">Starter</div><div class="price">$19<span>/mo</span></div><p>Paper mode only. No real orders.</p></div>
      <div class="plan"><div class="name">Pro</div><div class="price">$49<span>/mo</span></div><p>Paper mode only. No real orders.</p></div>
      <div class="plan"><div class="name">Elite</div><div class="price">$149<span>/mo</span></div><p>Paper mode only. No real orders.</p></div>
    </div>
  </div>
</section>

<footer class="site">
  <div class="wrap">
    <div>Paper Trading Bot · paper mode only · no real orders</div>
    <div>Crypto · Forex · Binary (paper)</div>
  </div>
</footer>
<script>window.MARKET_SYMBOLS = {json.dumps(bot.MARKET_SYMBOLS)};</script>
<script src="/app.js"></script>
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
            b = BOT["instance"]
            pos = b.get_position() if b else None
            if b:
                STATUS["balance"] = b.state["balance"]
            st = b.state if b else {}
            body = json.dumps({
                "running": STATUS.get("running"),
                "market": (b.market if b else STATUS.get("market")),
                "symbol": (b.args.symbol if b else STATUS.get("symbol")),
                "timeframe": (b.args.timeframe if b else STATUS.get("timeframe")),
                "strategy": (b.strategy if b else STATUS.get("strategy")),
                "expiry": (getattr(b.args, "expiry", 1) if b else STATUS.get("expiry")),
                "payout": (getattr(b.args, "payout", bot.BINARY_PAYOUT) if b else STATUS.get("payout")),
                "balance": (b.state["balance"] if b else STATUS.get("balance")),
                "started_at": STATUS.get("started_at"),
                "trades": len(_recent_trades(1000)),
                "position": pos,
                "binary_contract": st.get("binary_contract"),
                "regime": st.get("regime"),
                "wins": st.get("wins", 0),
                "losses": st.get("losses", 0),
                "closed_trades": st.get("closed_trades", 0),
                "realized_pnl": st.get("realized_pnl", 0.0),
                "config": b.config() if b else {},
                "demand": (b.state.get("demand") or {}) if b else {},
                "proxy": bool(bot.proxy_url()) if b else False,
    "live_mode": bool(getattr(b, "live_mode", False)) if b else False,
                "live_mode": bool(getattr(b, "live_mode", False)) if b else False,
            }).encode()
            self._send(200, body, "application/json")
            return
        if path == "/api/open_trade" and method == "POST":
            b = BOT["instance"]
            if not b:
                self._send(503, json.dumps({"error": "bot not ready"}).encode(), "application/json")
                return
            data = self._read_json()
            try:
                pos = b.open_trade(
                    side=str(data.get("side", "long")),
                    price=(float(data["price"]) if data.get("price") not in (None, "") else None),
                    stop=(float(data["stop"]) if data.get("stop") not in (None, "") else None),
                    target=(float(data["target"]) if data.get("target") not in (None, "") else None),
                    qty=(float(data["qty"]) if data.get("qty") not in (None, "") else None),
                )
                self._send(200, json.dumps({"ok": True, "position": pos}).encode(), "application/json")
            except Exception as exc:
                self._send(400, json.dumps({"ok": False, "error": str(exc)}).encode(), "application/json")
            return
        if path == "/api/close_trade" and method == "POST":
            b = BOT["instance"]
            if not b:
                self._send(503, json.dumps({"error": "bot not ready"}).encode(), "application/json")
                return
            data = self._read_json()
            try:
                res = b.close_trade(
                    price=(float(data["price"]) if data.get("price") not in (None, "") else None),
                    reason=str(data.get("reason", "manual")),
                )
                self._send(200, json.dumps({"ok": True, **res}).encode(), "application/json")
            except Exception as exc:
                self._send(400, json.dumps({"ok": False, "error": str(exc)}).encode(), "application/json")
            return
        if path == "/api/update_trade" and method == "POST":
            b = BOT["instance"]
            if not b:
                self._send(503, json.dumps({"error": "bot not ready"}).encode(), "application/json")
                return
            data = self._read_json()
            try:
                pos = b.update_trade(
                    stop=(float(data["stop"]) if data.get("stop") not in (None, "") else None),
                    target=(float(data["target"]) if data.get("target") not in (None, "") else None),
                )
                self._send(200, json.dumps({"ok": True, "position": pos}).encode(), "application/json")
            except Exception as exc:
                self._send(400, json.dumps({"ok": False, "error": str(exc)}).encode(), "application/json")
            return
        if path == "/api/run_cycle" and method == "POST":
            b = BOT["instance"]
            if not b:
                self._send(503, json.dumps({"error": "bot not ready"}).encode(), "application/json")
                return
            try:
                b.cycle()
                self._send(200, json.dumps({"ok": True}).encode(), "application/json")
            except Exception as exc:
                self._send(400, json.dumps({"ok": False, "error": str(exc)}).encode(), "application/json")
            return
        if path == "/api/set_config" and method == "POST":
            b = BOT["instance"]
            if not b:
                self._send(503, json.dumps({"ok": False, "error": "bot not ready"}).encode(), "application/json")
                return
            data = self._read_json()
            try:
                cfg = b.set_config(data)
                for key in ("market", "symbol", "timeframe", "strategy", "expiry", "payout"):
                    if key in cfg:
                        STATUS[key] = cfg[key]
                self._send(200, json.dumps({"ok": True, "config": cfg}).encode(), "application/json")
            except Exception as exc:
                self._send(400, json.dumps({"ok": False, "error": str(exc)}).encode(), "application/json")
            return
        if path == "/api/live":
            b = BOT["instance"]
            if not b:
                self._send(503, json.dumps({"ok": False, "error": "bot not ready"}).encode(), "application/json")
                return
            try:
                data = b.live_status()
                events = {}
                for key in ("closed", "settled"):
                    item = LIVE.get("data", {}).pop(key, None)
                    if item is not None:
                        events[key] = item
                data["events"] = events
                data["realtime_error"] = LIVE.get("error", "")
                self._send(200, json.dumps({"ok": True, **data}).encode(), "application/json")
            except Exception as exc:
                self._send(200, json.dumps({"ok": False, "error": str(exc)}).encode(), "application/json")
            return
        if path == "/api/scanner":
            b = BOT["instance"]
            if not b:
                self._send(503, json.dumps({"ok": False, "error": "bot not ready"}).encode(), "application/json")
                return
            try:
                res = b.scan_market()
                self._send(200, json.dumps({"ok": True, **res}).encode(), "application/json")
            except Exception as exc:
                self._send(400, json.dumps({"ok": False, "error": str(exc)}).encode(), "application/json")
            return
        if path == "/api/signals":
            b = BOT["instance"]
            if not b:
                self._send(503, json.dumps({"ok": False, "error": "bot not ready"}).encode(), "application/json")
                return
            try:
                scan = b.scan_signals()
                self._send(200, json.dumps({"ok": True, **scan}).encode(), "application/json")
            except Exception as exc:
                self._send(400, json.dumps({"ok": False, "error": str(exc)}).encode(), "application/json")
            return
        if path == "/api/set_strategy" and method == "POST":
            b = BOT["instance"]
            if not b:
                self._send(503, json.dumps({"error": "bot not ready"}).encode(), "application/json")
                return
            data = self._read_json()
            try:
                name = b.set_strategy(str(data.get("strategy", "")))
                STATUS["strategy"] = name
                self._send(200, json.dumps({"ok": True, "strategy": name}).encode(), "application/json")
            except Exception as exc:
                self._send(400, json.dumps({"ok": False, "error": str(exc)}).encode(), "application/json")
            return
        if path == "/app.js":
            self._send(200, APP_JS.encode(), "application/javascript")
            return
        # default: landing
        html = _landing(STATUS)
        self._send(200, html.encode(), "text/html; charset=utf-8")

    def _read_json(self):
        try:
            n = int(self.headers.get("Content-Length", "0"))
        except Exception:
            n = 0
        raw = self.rfile.read(n) if n > 0 else b"{}"
        try:
            return json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            return {}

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
