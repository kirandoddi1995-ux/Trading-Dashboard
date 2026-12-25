"""Temporary: how old quarterly results can be read (2017-2019 without page and data file). No prices, no returns."""
import datetime as dt, json, re, collections
from urllib.parse import quote
import exchange_probe as ep, exchange_extras as ex, nse_fundamental_load as nse, results_hold as rh
get = nse.make_get(ep.make_opener())
p = lambda *a: print("PROBE", *a)
S = "corporates-financial-results?index=equities&period=Quarterly"
def kind(x): return ("page" if str(x.get("resultDetailedDataLink") or "").startswith("http") else "") + ("xml" if str(x.get("xbrl") or "").endswith(".xml") else "") or "none"
def tryapi(x):
    q = "&".join(f"{a}={quote(str(x.get(b) or ''))}" for a, b in (("params", "params"), ("seq_id", "seqNumber"), ("industry", "industry"), ("frOldNewFlag", "oldNewFlag"), ("ind", "indAs"), ("format", "format")))
    return get(f"{ex.API}corporates-financial-results-data?index=equities&{q}")
for y, m in ((2010, 8), (2011, 11), (2013, 2), (2017, 2), (2017, 8), (2017, 11), (2018, 2), (2018, 5), (2018, 8), (2018, 11), (2019, 2), (2019, 5), (2019, 8)):
    try:
        r = rh._ask(get, S, dt.date(y, m, 8), dt.date(y, m, 14))
        p(y, m, len(r), collections.Counter((kind(x), x.get("oldNewFlag"), x.get("format"), x.get("indAs")) for x in r).most_common(8), "cum", collections.Counter(x.get("cumulative") for x in r), "rel", collections.Counter(x.get("relatingTo") for x in r), "per", collections.Counter(x.get("period") for x in r))
        done = set()
        for x in r:
            if (k := kind(x)) not in done:
                done.add(k)
                p(" ", k, {a: x.get(a) for a in ("symbol", "params", "seqNumber", "industry", "oldNewFlag", "indAs", "format", "reInd", "bank", "fromDate", "toDate", "difference", "resultDescription")})
                c, b = tryapi(x)
                p("   api", c, len(b), b[:60])
                try:
                    j = json.loads(b); inner = j.get("resultsData2") or j.get("resultsData1") or j
                    p("   keys", list(j)[:8], [(a, v) for a, v in (inner.items() if isinstance(inner, dict) else []) if re.search("profit|pro_|net", a, re.I)][:20])
                except Exception as e: p("   nojson", repr(e)[:80])
    except Exception as e: p(y, m, repr(e)[:150])
r = rh._ask(get, S, dt.date(2014, 8, 6), dt.date(2014, 8, 6))
for x in r[:2]:
    c, b = get(x["resultDetailedDataLink"]); p("HTML", re.sub(r"\s+", " ", b.decode("utf-8", "replace"))[:3500])
