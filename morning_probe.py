"""Throwaway: the free fund service and NSE's index file history (public figures, counts only)."""
import datetime as dt, json
import exchange_probe as ep, nse_fundamental_load as nfl, exchange_extras as ex, exchange_daily as ed, fund_nav, mf_metrics as mf
for q in ("uti nifty 50 index", "nifty"):
    f, cut = fund_nav.search(q); print("P", q, len(f), cut, list(f.items())[:4])
raw = fund_nav.history("120716"); s, d = mf.parse_bytes(raw); print("P 120716", json.loads(raw)["meta"]["scheme_name"], len(s), d, s.index[0].date(), s.index[-1].date(), len(raw))
try: fund_nav.history("999999999")
except fund_nav.FundError as e: print("P none:", e)
get = nfl.make_get(ep.make_opener()); now = dt.datetime.now(dt.timezone.utc)
for day in (dt.date(2026,12,23), dt.date(2026,11,10), dt.date(2026,11,24), dt.date(2026,3,2), dt.date(2025,9,1), dt.date(2025,6,2)):
    c, b = get(ex.index_url(day))
    try: r = ex.parse_indices(b, day, observed_at=now) if c == 200 else None
    except ed.FactError as e: r = str(e)
    print("P", day, c, len(b), r if not isinstance(r, list) else [(x["value"], len(json.dumps(x["detail"])), x["detail"].get("Nifty 50")) for x in r])
