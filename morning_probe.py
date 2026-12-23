"""Throwaway: the intraday module on real quotes. Prints counts and shapes only, no price."""
import datetime as dt, os, time
import intraday_view as iv, nse_industry, opening_range as orb
T = os.environ["UPSTOX_ANALYTICS_TOKEN"]; m = nse_industry.members(); names = sorted(m)[:220]; keys = {s: f"NSE_EQ|{m[s]['isin']}" for s in names}
now = dt.datetime.now(iv.IST); print(now)
live = iv.fetch(T, keys); print({k: v for k, v in live.items() if k != "quotes"}, len(live.get("quotes", {})))
rows, left = iv.table(live["quotes"], names, {n: 5e8 for n in names}, now.date())
print("rows", len(rows), "left out", {k: len(v) for k, v in left.items()}, "nulls", int(rows.isna().sum().sum()), "busy median", round(rows.busy.median(), 3))
print("gap>=2:", len(iv.keep(rows, gap=2)), "above:", len(iv.keep(rows, side="Above")), "below:", len(iv.keep(rows, side="Below")), "busy>=2:", len(iv.keep(rows, busy=2)))
print("largest abs change under 20:", bool(rows["change %"].abs().max() < 20), "in range 0-100:", bool(rows["price in range"].between(0, 100).all()))
t = time.time(); states = {}
for n in names[:20]:
    s = iv.opening(n, orb.fetch_minutes(None, T, keys[n], now.date(), now=now), 5e8)["state"].split(",")[0]; states[s] = states.get(s, 0) + 1
print("20 opening ranges", states, round(time.time() - t, 1), "s")
