"""Throwaway: shape of NSE quarterly results and shareholding answers (field names, dates, element names, counts; no figures)."""
import collections, datetime as dt, json, urllib.parse
import exchange_probe as ep, nse_fundamental_load as nfl, nse_xbrl as nx
get = nfl.make_get(ep.make_opener()); A = "https://www.nseindia.in/api/"
def j(url):
    c, b = get(url)
    try: return c, json.loads(b), len(b)
    except Exception: return c, b[:80], len(b)
def ctx(xml, end):
    i = nx.parse_instance(xml)
    if i is None: return "unreadable"
    spans = collections.Counter((str(a), str(b), (b - a).days) for a, b, _, d in i.contexts.values() if a and b and not d)
    names = [n for n, c, _ in i.facts if not i.contexts.get(c, (0, 0, 0, True))[3]]
    return {"spans": spans.most_common(8), "round": i.roundings[:3], "has": {k: names.count(k) for k in ("RevenueFromOperations", "Income", "ProfitBeforeTax", "ProfitLossForPeriod", "ProfitOrLossAttributableToOwnersOfParent", "OtherIncome", "FinanceCosts", "InterestEarned", "NetProfitLossForThePeriod", "ProfitLossForThePeriod", "InterestExpended")}, "eps": sorted({n for n in names if n.startswith("Basic")})[:4], "n": len(names)}
for s in ("TCS", "RELIANCE", "HDFCBANK", "BAJFINANCE", "SBILIFE", "TATAMOTORS"):
    c, r, n = j(f"{A}corporates-financial-results?index=equities&period=Quarterly&symbol={s}")
    r = r if isinstance(r, list) else []
    by = collections.Counter((x.get("toDate"), x.get("consolidated"), x.get("format"), x.get("bank"), x.get("cumulative")) for x in r)
    ds = sorted({dt.datetime.strptime(x["toDate"], "%d-%b-%Y").date() for x in r if x.get("toDate")}, reverse=True)
    print("P", s, c, n, len(r), "latest", [str(d) for d in ds[:9]])
    if r: print("P  fields", sorted(r[0]))
    print("P  newest", [k for k in by if k[0] and dt.datetime.strptime(k[0], "%d-%b-%Y").date() in ds[:2]])
    if ds:
        for x in [x for x in r if x.get("toDate") and dt.datetime.strptime(x["toDate"], "%d-%b-%Y").date() == ds[0]][:2]:
            cc, xml = get(x["xbrl"]) if ep.nse_url(x.get("xbrl")) else (None, b""); print("P  file", x.get("consolidated"), cc, len(xml), ctx(xml, ds[0]) if cc == 200 else x.get("xbrl"))
for u in (f"{A}integrated-filing-results?index=equities&symbol=TCS", f"{A}integrated-filing-results?&type=Integrated%20Filing-%20Financials&page=1&size=20&symbol=TCS", f"{A}integrated-filing-results?index=equities&period_ended=all&type=Integrated%20Filing-%20Financials&symbol=TCS&issuer=Tata%20Consultancy%20Services%20Limited", f"{A}integrated-filing-results?index=equities&from_date=01-10-2026&to_date=20-10-2026"):
    c, r, n = j(u); d = r.get("data") if isinstance(r, dict) else r; print("I", u[45:130], c, n, type(r).__name__, len(d) if isinstance(d, list) else d, sorted(d[0])[:40] if isinstance(d, list) and d and isinstance(d[0], dict) else "")
    if isinstance(d, list) and d and isinstance(d[0], dict): print("I  first", {k: (str(v)[:90]) for k, v in d[0].items() if not str(v).replace(".", "").replace("-", "").isdigit()})
for u in (f"{A}corporate-share-holdings-master?index=equities&symbol=TCS", f"{A}corporate-share-holdings-master?index=equities&from_date=01-10-2026&to_date=31-10-2026"):
    c, r, n = j(u); d = r if isinstance(r, list) else (r.get("data") if isinstance(r, dict) else None); print("S", u[45:], c, n, len(d or []), sorted(d[0]) if d else r)
    if d:
        print("S  dates", collections.Counter(x.get("date") for x in d).most_common(6)); x = d[0]; print("S  first", {k: str(v)[:100] for k, v in x.items() if "xbrl" in k.lower() or "date" in k.lower()})
        link = next((v for k, v in x.items() if "xbrl" in k.lower() and str(v).startswith("http")), None)
        if link:
            cc, xml = get(link); i = nx.parse_instance(xml); print("S  file", cc, len(xml), "facts", len(i.facts) if i else None)
            if i:
                names = collections.Counter(n for n, _, _ in i.facts); print("S  names", names.most_common(40)); print("S  ctx", sorted({c for n, c, _ in i.facts if "Percentage" in n and "Shareholding" in n})[:90])
