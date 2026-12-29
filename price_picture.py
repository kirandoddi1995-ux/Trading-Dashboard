"""The chart that moves with the finger: TradingView's open chart library (Apache 2.0, kept in `vendor/lightweight-charts`, never loaded from elsewhere) with the zones traders call "smart money concepts" drawn on it.

Descriptive. None of the zones has passed a test here; PREREG29 tests two ways of trading them.
Failure model (written before the code):
- A turning point is only known when later candles have shown it. Everything here counts it from TURN candles later, so the picture never shows a break that nobody could have seen on its day.
- A zone the price has since run through is no zone: filled gaps and broken blocks are left out.
- Hundreds of zones hide the price: only the nearest few are drawn.
- A company's name or a figure must not become program text in the page: everything goes in as JSON with "<" written as a code.
- No network: the library is part of the page."""
from __future__ import annotations

import datetime as dt
import functools
import hashlib
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

LIBRARY, SHA256 = Path(__file__).with_name("vendor") / "lightweight-charts" / "lightweight-charts.standalone.production.js", "c46c8cf0ece6dbb2c827220ac3c4f530b839766b3f87ec604c6e4a4587f48cbd"
TURN, SMALLEST, MOST_GAPS, MOST_BLOCKS, MOST_MARKS, HEIGHT, LEAST_BARS, MOST_BARS = 2, 0.003, 4, 3, 8, 620, 20, 750
AVERAGES = ((9, "#f59e0b"), (15, "#3b82f6"), (20, "#22c55e"), (50, "#e879f9"), (200, "#ef4444"))


def turning_points(x: np.ndarray) -> np.ndarray:
    """Where x is higher than TURN values on each side (of equals the first). Known only TURN values later."""
    if len(x) < 2 * TURN + 1:
        return np.array([], dtype=int)
    around, middle = np.lib.stride_tricks.sliding_window_view(x, 2 * TURN + 1), x[TURN:len(x) - TURN]
    return np.flatnonzero((middle == around.max(axis=1)) & (middle > around[:, :TURN].max(axis=1))) + TURN


def breaks(bars: pd.DataFrame) -> list[dict[str, Any]]:
    """Each first close beyond the last known top or bottom: {at, up, level, since, turns}. `turns`: the break before it went the other way ("change of character"), otherwise the way goes on ("break of structure")."""
    h, l, c = (bars[n].to_numpy(dtype=float) for n in ("High", "Low", "Close"))
    tops, bottoms, out, used = turning_points(h), turning_points(-l), [], {True: -1, False: -1}
    for n in range(len(c)):
        for up, points, line in ((True, tops, h), (False, bottoms, l)):
            known = np.searchsorted(points, n - TURN, side="right")
            if known and points[known - 1] != used[up] and (c[n] > line[points[known - 1]] if up else c[n] < line[points[known - 1]]):
                used[up] = points[known - 1]
                out.append({"at": n, "up": up, "level": float(line[used[up]]), "since": int(used[up]), "turns": bool(out and out[-1]["up"] != up)})
    return out


def gaps(bars: pd.DataFrame) -> list[dict[str, Any]]:
    """What is still open of the gaps between three candles ("fair value gaps"): {at, up, bottom, top}."""
    h, l = (bars[n].to_numpy(dtype=float) for n in ("High", "Low"))
    out = []
    for n in range(1, len(h) - 1):
        up = l[n + 1] > h[n - 1]
        if not up and not h[n + 1] < l[n - 1]:
            continue
        bottom, top = (h[n - 1], min(l[n + 1], l[n + 2:].min(initial=np.inf))) if up else (max(h[n + 1], h[n + 2:].max(initial=-np.inf)), l[n - 1])
        if top / bottom - 1.0 >= SMALLEST:
            out.append({"at": n, "up": bool(up), "bottom": float(bottom), "top": float(top)})
    return out


def blocks(bars: pd.DataFrame, broken: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The last candle against the way before each break ("order block"), while no later close has gone through it: {at, up, bottom, top}."""
    o, h, l, c = (bars[n].to_numpy(dtype=float) for n in ("Open", "High", "Low", "Close"))
    out: dict[int, dict[str, Any]] = {}
    for b in broken:
        way = slice(b["since"], b["at"] + 1)
        start = b["since"] + int(np.argmin(l[way]) if b["up"] else np.argmax(h[way]))
        against = [n for n in range(max(start - 3, 0), b["at"]) if (c[n] < o[n] if b["up"] else c[n] > o[n])]
        if not against:
            continue
        n = against[-1]
        later = c[b["at"] + 1:]
        if not (later < l[n]).any() if b["up"] else not (later > h[n]).any():
            out[n] = {"at": n, "up": b["up"], "bottom": float(l[n]), "top": float(h[n])}
    return list(out.values())


def sweeps(bars: pd.DataFrame) -> list[dict[str, Any]]:
    """Candles that went beyond the last known top or bottom and closed back inside ("liquidity sweep"): {at, up}. `up`: the dip was below a bottom."""
    h, l, c = (bars[n].to_numpy(dtype=float) for n in ("High", "Low", "Close"))
    tops, bottoms, out = turning_points(h), turning_points(-l), []
    for n in range(len(c)):
        low, high = np.searchsorted(bottoms, n - TURN, side="right"), np.searchsorted(tops, n - TURN, side="right")
        if low and l[n] < l[bottoms[low - 1]] < c[n]:
            out.append({"at": n, "up": True})
        elif high and h[n] > h[tops[high - 1]] > c[n]:
            out.append({"at": n, "up": False})
    return out


def nearest(found: Sequence[dict[str, Any]], price: float, most: int) -> list[dict[str, Any]]:
    """The zones closest to the price."""
    return sorted(found, key=lambda z: max(z["bottom"] - price, price - z["top"], 0.0))[:most]


def zones(bars: pd.DataFrame) -> dict[str, list[dict[str, Any]]]:
    """All that is drawn, the nearest or newest few of each kind."""
    price, broken = float(bars["Close"].iloc[-1]), breaks(bars)
    return {"gaps": nearest(gaps(bars), price, MOST_GAPS), "blocks": nearest(blocks(bars, broken), price, MOST_BLOCKS), "breaks": broken[-MOST_MARKS:], "sweeps": sweeps(bars)[-MOST_MARKS:]}


def words(bars: pd.DataFrame, found: Mapping[str, Sequence[Mapping[str, Any]]]) -> list[str]:
    """The picture in plain sentences."""
    day, price, out = lambda n: f"{bars.index[n]:%d %b %Y}", float(bars["Close"].iloc[-1]), []
    if found["breaks"]:
        b = found["breaks"][-1]
        out.append(f"**Structure:** on {day(b['at'])} it closed {'above its last top' if b['up'] else 'below its last bottom'} ({b['level']:,.2f}); " + ("the break before that went the other way." if b["turns"] else "the break before that went the same way."))
    for kind, name in (("gaps", "gap"), ("blocks", "order block")):
        for z in found[kind][:2]:
            where = "the price is inside it" if z["bottom"] <= price <= z["top"] else f"{abs((z['top'] if z['top'] < price else z['bottom']) / price - 1) * 100:.1f}% {'below' if z['top'] < price else 'above'} the price"
            out.append(f"**{'Buyers' if z['up'] else 'Sellers'}' {name}:** {z['bottom']:,.2f} to {z['top']:,.2f}, from {day(z['at'])}; {where}.")
    if found["sweeps"]:
        s = found["sweeps"][-1]
        out.append(f"**Last sweep:** on {day(s['at'])} it went {'below a bottom and closed above it' if s['up'] else 'above a top and closed below it'} again.")
    return out


@functools.lru_cache(maxsize=1)
def library() -> str:
    """The chart library; an error when the file is not the one that was checked."""
    raw = LIBRARY.read_bytes()
    if hashlib.sha256(raw).hexdigest() != SHA256:
        raise ValueError("the chart library is not the file that was checked")
    return raw.decode("utf-8")


def rsi(close: pd.Series, length: int = 14) -> pd.Series:
    """Wilder's RSI, blank until it has `length` changes."""
    move = close.diff()
    up, down = (x.clip(lower=0).ewm(alpha=1 / length, adjust=False, min_periods=length).mean() for x in (move, -move))
    return 100.0 - 100.0 / (1.0 + up / down.where(down > 0)).where(down > 0, np.inf).where(up.notna())


def beside(bars: pd.DataFrame, bench: pd.Series | None, when: Sequence[str], today: dt.date | None = None) -> dict[str, Any]:
    """The index drawn to begin at the stock's first close, up to its own last day, and the highest and lowest price of the last week and month that is over on `today` (without it: on the last candle's day)."""
    out: dict[str, Any] = {"index": [], "levels": []}
    if bench is not None and len(bench):
        there = bench.copy()
        there.index = pd.DatetimeIndex(there.index).tz_localize(None).normalize()
        shown = pd.DatetimeIndex(bars.index).tz_localize(None).normalize()
        there = np.where(shown <= there.index[-1], there.reindex(shown, method="ffill").to_numpy(dtype=float), np.nan)          # yesterday's index is not today's
        known = np.flatnonzero(np.isfinite(there))
        if len(known):
            scaled = there * float(bars["Close"].iloc[known[0]]) / there[known[0]]
            out["index"] = [{"time": t, "value": round(float(v), 2)} for t, v in zip(when, scaled, strict=True) if np.isfinite(v)]
    days = pd.DatetimeIndex(bars.index).tz_localize(None)
    now = pd.Timestamp(today or days[-1])
    if len(days) > 1 and (np.diff(days) < np.timedelta64(6, "D")).mean() > 0.5:          # daily candles only
        for span, name in (("W", "week"), ("M", "month")):
            spans, running = days.to_period(span), now.to_period(span)
            over = sorted(p for p in set(spans) if p < running or (span == "W" and p == running and now.weekday() > 4))
            if not over:
                continue
            last = bars[spans == over[-1]]
            out["levels"] += [{"name": f"last {name} high", "price": round(float(last["High"].max()), 2)}, {"name": f"last {name} low", "price": round(float(last["Low"].min()), 2)}]
    return out


def data(bars: pd.DataFrame, bench: pd.Series | None = None, today: dt.date | None = None) -> dict[str, Any]:
    """What the page draws, as plain lists."""
    when = [f"{d:%Y-%m-%d}" for d in bars.index]
    line = lambda s: [{"time": t, "value": round(float(v), 2)} for t, v in zip(when, s, strict=True) if np.isfinite(v)]
    found = zones(bars)
    box = lambda z: {"from": when[z["at"]], "to": when[-1], "low": z["bottom"], "high": z["top"], "up": z["up"]}
    return {"candles": [{"time": t, "open": o, "high": h, "low": l, "close": c} for t, o, h, l, c in zip(when, *(bars[n].astype(float).round(2).tolist() for n in ("Open", "High", "Low", "Close")), strict=True)],
            "volume": [{"time": t, "value": float(v), "color": "#22c55e55" if c >= o else "#ef444455"} for t, v, o, c in zip(when, bars["Volume"].fillna(0.0), bars["Open"], bars["Close"], strict=True)],
            "averages": [{"name": str(n), "color": color, "line": line(bars["Close"].ewm(span=n, adjust=False).mean() if n < 20 else bars["Close"].rolling(n).mean())} for n, color in AVERAGES if len(bars) >= n], "rsi": line(rsi(bars["Close"])), **beside(bars, bench, when, today),
            "gaps": [box(z) for z in found["gaps"]], "blocks": [box(z) for z in found["blocks"]],
            "breaks": [{"from": when[b["since"]], "to": when[b["at"]], "level": b["level"], "up": b["up"], "turns": b["turns"]} for b in found["breaks"]], "sweeps": [{"time": when[s["at"]], "up": s["up"]} for s in found["sweeps"]]}


PAGE = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>
html,body{margin:0;background:#0b0f17;color:#cbd5e1;font:13px system-ui,-apple-system,"Segoe UI",sans-serif;height:100%}
#all{display:flex;flex-direction:column;height:100%}#keys{display:flex;flex-wrap:wrap;gap:6px;padding:8px}
button{background:#141b28;color:#94a3b8;border:1px solid #243047;border-radius:999px;padding:7px 12px;font:inherit;cursor:pointer}
button[aria-pressed=true]{background:#1e3a5f;color:#e2e8f0;border-color:#3b82f6}button:focus-visible{outline:2px solid #93c5fd}
#read{padding:0 10px 6px;min-height:18px;font-variant-numeric:tabular-nums}#chart{flex:1;min-height:0}</style></head><body><div id="all"><div id="keys"></div><div id="read"></div><div id="chart"></div></div>
<script>/*LIBRARY*/</script><script>
const D=/*DATA*/,L=LightweightCharts;
const chart=L.createChart(document.getElementById('chart'),{autoSize:true,layout:{background:{color:'#0b0f17'},textColor:'#94a3b8',attributionLogo:true,panes:{separatorColor:'#243047'}},grid:{vertLines:{color:'#131b29'},horzLines:{color:'#131b29'}},crosshair:{mode:0},rightPriceScale:{borderColor:'#243047'},timeScale:{borderColor:'#243047',rightOffset:4}});
const price=chart.addSeries(L.CandlestickSeries,{upColor:'#22c55e',downColor:'#ef4444',wickUpColor:'#22c55e',wickDownColor:'#ef4444',borderVisible:false});price.setData(D.candles);
class Boxes{constructor(list,draw){this.list=list;this.draw=draw;this.on=true;this.view={zOrder:()=>'bottom',renderer:()=>({draw:t=>this.paint(t)})}}
attached(p){this.again=p.requestUpdate}updateAllViews(){}paneViews(){return[this.view]}show(v){this.on=v;this.again&&this.again()}
paint(t){if(!this.on)return;const s=chart.timeScale();t.useMediaCoordinateSpace(({context:c,mediaSize:m})=>{for(const z of this.list){const a=s.timeToCoordinate(z.from);let b=s.timeToCoordinate(z.to);if(b===null||b<0)continue;this.draw(c,z,a===null?0:a,b,m)}})}}
const zone=(name,up,down,dash)=>(c,z,a,b,m)=>{const y1=price.priceToCoordinate(z.high),y2=price.priceToCoordinate(z.low);if(y1===null||y2===null)return;const w=Math.max(b-a+14,14);c.fillStyle=(z.up?up:down)+'2e';c.fillRect(a,y1,w,Math.max(y2-y1,2));c.strokeStyle=(z.up?up:down)+'99';c.setLineDash(dash);c.strokeRect(a,y1,w,Math.max(y2-y1,2));c.setLineDash([]);c.fillStyle=z.up?up:down;c.font='11px system-ui,sans-serif';c.fillText(name,Math.max(a,0)+4,y1-3)};
const G=new Boxes(D.gaps,zone('gap','#38bdf8','#fb923c',[3,3])),B=new Boxes(D.blocks,zone('order block','#34d399','#f87171',[]));
const S=new Boxes(D.breaks,(c,z,a,b)=>{const y=price.priceToCoordinate(z.level);if(y===null)return;c.strokeStyle=c.fillStyle=z.up?'#4ade80':'#f87171';c.setLineDash([5,3]);c.beginPath();c.moveTo(a,y);c.lineTo(b,y);c.stroke();c.setLineDash([]);c.font='11px system-ui,sans-serif';if(a>0)c.fillText(z.turns?'turns':'goes on',a+2,y+(z.up?-4:12))});
[G,B,S].forEach(x=>price.attachPrimitive(x));
const marks=D.sweeps.map(s=>({time:s.time,position:s.up?'belowBar':'aboveBar',shape:s.up?'arrowUp':'arrowDown',color:s.up?'#facc15':'#c084fc',text:'sweep'})),M=L.createSeriesMarkers(price,marks);
const lines=D.averages.map(a=>{const s=chart.addSeries(L.LineSeries,{color:a.color,lineWidth:1.5,priceLineVisible:false,lastValueVisible:false,crosshairMarkerVisible:false});s.setData(a.line);return[a,s]});
const vol=chart.addSeries(L.HistogramSeries,{priceScaleId:'v',priceFormat:{type:'volume'},priceLineVisible:false,lastValueVisible:false});vol.setData(D.volume);vol.priceScale().applyOptions({scaleMargins:{top:.84,bottom:0}});
let rsi=null;const setRsi=v=>{if(v&&!rsi){rsi=chart.addSeries(L.LineSeries,{color:'#a78bfa',lineWidth:1.5,priceLineVisible:false},1);rsi.setData(D.rsi);[30,70].forEach(p=>rsi.createPriceLine({price:p,color:'#475569',lineWidth:1,lineStyle:2,axisLabelVisible:true}));chart.panes()[1].setHeight(110)}else if(!v&&rsi){chart.removeSeries(rsi);rsi=null}};
const nifty=chart.addSeries(L.LineSeries,{color:'#94a3b8',lineWidth:2,lineStyle:2,priceLineVisible:false,lastValueVisible:false,crosshairMarkerVisible:false,visible:false,title:D.index.length?'NIFTY':''});nifty.setData(D.index);
let levels=[];const setLevels=v=>{levels.forEach(l=>price.removePriceLine(l));levels=v?D.levels.map(z=>price.createPriceLine({price:z.price,color:'#64748b',lineWidth:1,lineStyle:1,axisLabelVisible:true,title:z.name})):[]};
const some=(names,v)=>lines.forEach(([a,s])=>names.includes(a.name)&&s.applyOptions({visible:v}));
const all=[['Gaps',true,v=>G.show(v)],['Order blocks',true,v=>B.show(v)],['Breaks',true,v=>S.show(v)],['Sweeps',false,v=>M.setMarkers(v?marks:[])],['Averages 20, 50, 200',true,v=>some(['20','50','200'],v)],['Averages 9, 15',false,v=>some(['9','15'],v)],['Volume',true,v=>vol.applyOptions({visible:v})],['RSI',false,setRsi],...(D.index.length?[['NIFTY beside it',false,v=>nifty.applyOptions({visible:v})]]:[]),...(D.levels.length?[['Last week and month',false,setLevels]]:[])];
for(const[name,on,act]of all){const b=document.createElement('button');b.type='button';b.textContent=name;b.setAttribute('aria-pressed',on);act(on);b.onclick=()=>{const v=b.getAttribute('aria-pressed')!=='true';b.setAttribute('aria-pressed',v);act(v)};document.getElementById('keys').append(b)}
const read=document.getElementById('read'),n=x=>x.toLocaleString('en-IN',{minimumFractionDigits:2,maximumFractionDigits:2}),at=new Map(D.candles.map((c,i)=>[c.time,i]));
const tell=i=>{const c=D.candles[i],p=D.candles[i-1],m=p?(c.close/p.close-1)*100:0;read.textContent=`${c.time}   open ${n(c.open)}   high ${n(c.high)}   low ${n(c.low)}   close ${n(c.close)}   ${m>=0?'+':''}${m.toFixed(2)}%`};
chart.subscribeCrosshairMove(e=>{const i=e.time===undefined?undefined:at.get(typeof e.time==='string'?e.time:`${e.time.year}-${String(e.time.month).padStart(2,'0')}-${String(e.time.day).padStart(2,'0')}`);tell(i===undefined?D.candles.length-1:i)});tell(D.candles.length-1);
chart.timeScale().setVisibleLogicalRange({from:D.candles.length-Math.min(D.candles.length,innerWidth<600?70:150),to:D.candles.length+4});
</script></body></html>"""


def page(bars: pd.DataFrame, bench: pd.Series | None = None, today: dt.date | None = None) -> str:
    """The whole chart as one page without any address in it that is loaded."""
    text = json.dumps(data(bars, bench, today), separators=(",", ":"), allow_nan=False).replace("<", "\\u003c")
    return PAGE.replace("/*DATA*/", text, 1).replace("/*LIBRARY*/", library(), 1)
