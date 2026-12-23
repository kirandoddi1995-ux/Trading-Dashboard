"""Throwaway: what the provider gives for a stock whose share code changed today. Prints counts and ratios only."""
import datetime as dt, os
import momentum_paper as paper, intraday_view as iv
T = os.environ["UPSTOX_ANALYTICS_TOKEN"]; today = dt.datetime.now(iv.IST).date(); print(dt.datetime.now(iv.IST))
K = {"old": "NSE_EQ|INE323A01026", "new": "NSE_EQ|INE323A01034", "ujj": "NSE_EQ|INE551W01018"}
q = iv.fetch(T, K); print("quotes", sorted(q.get("quotes", {})), q.get("error")); print({k: iv._figures(v, today) if isinstance(iv._figures(v, today), str) else "ok" for k, v in q["quotes"].items()})
load = paper.upstox_loader(T, today=today, days=900, attempts=1); got = {}
for k, key in K.items():
    try:
        b = load(key); got[k] = b; print(k, "bars", len(b), b.index[0].date(), b.index[-1].date())
    except Exception as exc: print(k, type(exc).__name__, str(exc)[:80])
if {"old", "new"} <= set(got):
    r = (got["old"].Close / got["new"].Close).dropna(); print("ratio old/new", round(r.min(), 3), round(r.max(), 3), len(r))
if "new" in q["quotes"] and "new" in got: print("live prev close / last new bar", round((q["quotes"]["new"]["last_price"] - q["quotes"]["new"]["net_change"]) / got["new"].Close.iloc[-1], 3))
