"""Throwaway: status codes of the daily candle request by length and end day (no prices)."""
import datetime as dt, os, urllib.parse, requests
T = os.environ["UPSTOX_ANALYTICS_TOKEN"]; today = dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).date()
for key in ("NSE_INDEX|Nifty 50", "NSE_EQ|INE263A01024"):
    for days in (30, 400, 1000, 1500, 3000):
        for back in (0, 1):
            end = today - dt.timedelta(days=back); start = today - dt.timedelta(days=days)
            r = requests.get(f"https://api.upstox.com/v3/historical-candle/{urllib.parse.quote(key, safe='')}/days/1/{end}/{start}", headers={"Accept": "application/json", "Authorization": f"Bearer {T}"}, timeout=30)
            try: j = r.json(); n = len((j.get("data") or {}).get("candles") or []); err = [e.get("errorCode") or e.get("error_code") for e in j.get("errors") or []]
            except ValueError: n, err = -1, "not json"
            print("P", key.split("|")[0], days, "end", -back, r.status_code, "bars", n, err)
