"""Throwaway: what the full quote and the 30-minute candle say in the session. Prints field names, counts and differences only."""
import datetime as dt, json, os, statistics, time
import nse_industry, requests
import pandas as pd
IST = dt.timezone(dt.timedelta(hours=5, minutes=30)); H = {"Accept": "application/json", "Authorization": "Bearer " + os.environ["UPSTOX_ANALYTICS_TOKEN"]}
m = nse_industry.members(); names = sorted(m)[:220]; keys = {f"NSE_EQ|{m[s]['isin']}": s for s in names}
def get(path, **p):
    t = time.time(); r = requests.get("https://api.upstox.com" + path, headers=H, params=p, timeout=20)
    print(path[:45], r.status_code, len(r.content), round(time.time() - t, 2), "s", flush=True); return r.json() if r.status_code == 200 else (print(r.text[:300]) or {})
now = dt.datetime.now(IST); print(now)
q = get("/v2/market-quote/quotes", instrument_key=",".join(keys)).get("data", {})
l = get("/v3/market-quote/ltp", instrument_key=",".join(keys)).get("data", {})
Q = {keys.get(v.get("instrument_token")): v for v in q.values()}; L = {keys.get(v.get("instrument_token")): v for v in l.values()}
one = next(iter(Q.values()), {}); print("quote fields", sorted(one), "ohlc", sorted(one.get("ohlc") or {}), "stamp", one.get("timestamp"), "ltt", one.get("last_trade_time"), "types", {k: type(v).__name__ for k, v in one.items()})
print("n", len(Q), len(L), "matched", len(set(Q) & set(L)), "None keys", None in Q)
d = [abs(((v["last_price"] - v["net_change"]) / L[s]["cp"] - 1) * 100) for s, v in Q.items() if s in L and L[s].get("cp") and v.get("net_change") is not None]
print("prev close: last-net_change vs cp max diff %", max(d, default=None)); print("ohlc.close==last", sum(v["ohlc"]["close"] == v["last_price"] for v in Q.values()), "ohlc.close==cp", sum(v["ohlc"]["close"] == L[s]["cp"] for s, v in Q.items() if s in L))
print("average_price within day range", sum(v["ohlc"]["low"] <= (v.get("average_price") or 0) <= v["ohlc"]["high"] for v in Q.values()), "volume same as ltp feed within 5%", sum(abs(v["volume"] / L[s]["volume"] - 1) < .05 for s, v in Q.items() if s in L and L[s]["volume"]))
o = get("/v3/market-quote/ohlc", instrument_key=",".join(keys), interval="I30").get("data", {})
x = next(iter(o.values()), {}); print("ohlc v3", sorted(x), {k: (dt.datetime.fromtimestamp(x[k]["ts"] / 1000, IST).strftime("%H:%M") if x.get(k) else None) for k in ("live_ohlc", "prev_ohlc")})
import opening_range as orb
diffs, times = [], []
for s in names[:6]:
    t = time.time(); b = orb.fetch_minutes(None, os.environ["UPSTOX_ANALYTICS_TOKEN"], f"NSE_EQ|{m[s]['isin']}", now.date(), now=now); times.append(round(time.time() - t, 2))
    vwap = ((b.High + b.Low + b.Close) / 3 * b.Volume).sum() / b.Volume.sum(); diffs.append(round((Q[s]["average_price"] / vwap - 1) * 100, 3)); print("minutes", len(b), "first", b.index[0].strftime("%H:%M"), "vol ratio", round(b.Volume.sum() / Q[s]["volume"], 3))
print("average_price vs own VWAP %", diffs, "secs", times)
