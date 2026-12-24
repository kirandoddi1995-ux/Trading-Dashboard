"""Throwaway: status codes and rate-limit headers of the candle request (no prices)."""
import datetime as dt, os, urllib.parse, requests
T = os.environ["UPSTOX_ANALYTICS_TOKEN"]; now = dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))); today = now.date()
print("P", now.strftime("%H:%M:%S"))
for key in ("NSE_INDEX|Nifty 50", "NSE_EQ|INE263A01024"):
    q = urllib.parse.quote(key, safe="")
    for path in (f"{q}/days/1/{today}/{today - dt.timedelta(days=30)}", f"intraday/{q}/minutes/1"):
        for auth in (True, False):
            r = requests.get(f"https://api.upstox.com/v3/historical-candle/{path}", headers={"Accept": "application/json", **({"Authorization": f"Bearer {T}"} if auth else {})}, timeout=30)
            print("P", key[:6], path.split("/")[-3][:8], "token" if auth else "no token", r.status_code, {k: v for k, v in r.headers.items() if "limit" in k.lower() or "retry" in k.lower() or k.lower() in ("server", "via")})
