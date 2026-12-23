"""Throwaway: does Upstox's last price carry NSE's 9:08 auction price before 9:15? Prints times, counts and differences only."""
import datetime as dt, json, os, statistics, sys, time
import exchange_probe as ep, nse_fundamental_load as nfl, nse_industry
import requests
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
members = nse_industry.members()
def sample(get):
    now = dt.datetime.now(IST)
    code, body = get("https://www.nseindia.in/api/market-data-pre-open?key=FO")
    gaps, stamp, extra = {}, None, {}
    if code == 200:
        a = json.loads(body); stamp = a.get("timestamp")
        for r in a.get("data", []):
            m = r["metadata"]
            if m.get("iep") and m.get("previousClose") and m["symbol"] in members:
                gaps[m["symbol"]] = (float(m["iep"]) / float(m["previousClose"]) - 1) * 100
        extra = {"n": len(a.get("data", [])), "no_iep": sum(not r["metadata"].get("iep") for r in a.get("data", []))}
    names = sorted(gaps)[:200]
    keys = {f"NSE_EQ|{members[s]['isin']}": s for s in names}
    r = requests.get("https://api.upstox.com/v3/market-quote/ltp", headers={"Accept": "application/json", "Authorization": "Bearer " + os.environ["UPSTOX_ANALYTICS_TOKEN"]}, params={"instrument_key": ",".join(keys)}, timeout=15)
    got = {}
    if r.status_code == 200:
        for v in r.json()["data"].values():
            s = keys.get(str(v.get("instrument_token")).replace(":", "|"))
            if s: got[s] = v
    diff = [abs((v["last_price"] / v["cp"] - 1) * 100 - gaps[s]) for s, v in got.items() if v.get("cp")]
    print(json.dumps({"ist": f"{now:%H:%M:%S}", "nse": code, "nse_stamp": stamp, **extra, "upstox": r.status_code, "compared": len(diff),
        "median_diff_pct": round(statistics.median(diff), 3) if diff else None, "within_0.05": sum(d <= 0.05 for d in diff),
        "ltp_equals_cp": sum(v["last_price"] == v.get("cp") for v in got.values()), "volume_positive": sum((v.get("volume") or 0) > 0 for v in got.values()),
        "nse_median_abs_gap": round(statistics.median(map(abs, gaps.values())), 3) if gaps else None, "fields": sorted(next(iter(got.values()), {}))}), flush=True)
get = nfl.make_get(ep.make_opener())
sample(get)
if len(sys.argv) > 1:
    for t in ("09:01:00", "09:05:00", "09:07:30", "09:08:15", "09:08:45", "09:09:30", "09:10:30", "09:12:00", "09:14:00", "09:14:50", "09:16:00"):
        h, m, s = map(int, t.split(":"))
        due = dt.datetime.now(IST).replace(hour=h, minute=m, second=s, microsecond=0)
        wait = (due - dt.datetime.now(IST)).total_seconds()
        if wait > 0: time.sleep(wait)
        try: sample(get)
        except Exception as e: print(t, type(e).__name__, flush=True)
