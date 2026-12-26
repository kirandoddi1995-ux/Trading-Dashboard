"""Temporary probe 17: what the home page answers now."""
import exchange_probe as ep
o = ep.make_opener()
for url in (ep.NSE_HOME, "https://www.nseindia.com/api/fiidiiTradeReact", "https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv", "https://www.nseindia.com/all-reports"):
    r = ep.fetch(o, url)
    print("PROBE", url, {k: (v if k != "body" else len(v or b"")) for k, v in r.items()}, (r.get("body") or b"")[:300])
