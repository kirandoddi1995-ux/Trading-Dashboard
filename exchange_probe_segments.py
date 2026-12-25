"""Temporary: what the odd falls are. Prices of old days only, to repair data."""
import datetime as dt, json
import exchange_probe as ep, nse_fundamental_load as nse, results_hold as rh
get = nse.make_get(ep.make_opener())
def f(code, days):
    sym = None
    for d in days:
        rows = rh._file(get, "EQUITIES/{year}/{month}/cm{day}bhav.csv.zip", "cm/BhavCopy_NSE_CM_0_0_0_", d) or []
        for r in rows:
            if r.get("ISIN", "").strip() == code: sym = r["SYMBOL"].strip(); print("PROBE", d, sym, r["SERIES"], "move", round(float(r["CLOSE"]) / float(r["PREVCLOSE"]) - 1, 3), "value cr", round(float(r["TOTTRDVAL"]) / 1e7, 1))
    return sym
D = dt.date
for code, days in (("INE484C01014", [D(2016,3,14), D(2016,3,15), D(2016,3,16), D(2016,3,17)]), ("INE040H01021", [D(2013,2,27), D(2013,2,28)]), ("INE808B01016", [D(2013,5,30), D(2013,5,31)])):
    s = f(code, days)
    if s:
        a, b = days[0] - dt.timedelta(days=60), days[-1] + dt.timedelta(days=30)
        for path in ("corporates-corporateActions?index=equities", "corporate-announcements?index=equities"):
            try:
                c, body = get(f"https://www.nseindia.in/api/{path}&symbol={s.replace('&','%26')}&from_date={a:%d-%m-%Y}&to_date={b:%d-%m-%Y}")
                for r in json.loads(body)[:12]: print("PROBE  ", s, r.get("exDate") or r.get("an_dt"), r.get("subject") or r.get("desc"), str(r.get("attchmntText") or "")[:200])
            except Exception as e: print("PROBE", s, path, repr(e)[:100])
