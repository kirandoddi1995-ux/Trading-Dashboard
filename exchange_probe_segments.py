"""Temporary: the layouts of old result pages, and May 2018. No prices, no returns."""
import datetime as dt, html, json, re, collections
from urllib.parse import quote
import exchange_probe as ep, exchange_extras as ex, nse_fundamental_load as nse, results_hold as rh, nse_quarterly_load as nq
get = nse.make_get(ep.make_opener())
p = lambda *a: print("PROBE", *a)
S = "corporates-financial-results?index=equities&period=Quarterly"
def api(x):
    q = "&".join(f"{a}={quote(str(x.get(b) or ''))}" for a, b in (("params", "params"), ("seq_id", "seqNumber"), ("industry", "industry"), ("frOldNewFlag", "oldNewFlag"), ("ind", "indAs"), ("format", "format")))
    return get(f"{ex.API}corporates-financial-results-data?index=equities&{q}")
def text(b):
    s = re.sub(r"(?is)<script.*?</script>|<!--.*?-->", " ", b.decode("utf-8", "replace")); return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " | ", s)))
def one(rows, want):
    return next((x for x in rows if want(x)), None)
for day, wants in ((dt.date(2017, 9, 8), ("Consolidated", "Non-Consolidated", "B")), (dt.date(2017, 11, 9), ("Consolidated", "Non-Consolidated", "B")), (dt.date(2018, 2, 9), ("Consolidated", "B"))):
    try: r = rh._ask(get, S, day - dt.timedelta(days=5), day)
    except RuntimeError as e: p(day, e); continue
    for w in wants:
        x = one(r, lambda x: (x.get("bank") not in (None, "N")) if w == "B" else x.get("consolidated") == w and x.get("bank") == "N")
        if not x: p(day, w, "none", collections.Counter((x.get("consolidated"), x.get("bank")) for x in r)); continue
        c, b = get(x["resultDetailedDataLink"]); p(day, w, x["symbol"], x["indAs"], c, re.sub(r"(\| )+", "| ", text(b))[:2600])
for day in (dt.date(2018, 8, 13), dt.date(2019, 8, 13)):
    try: r = rh._ask(get, S, day - dt.timedelta(days=5), day)
    except RuntimeError as e: p(day, e); continue
    for w in ("Consolidated", "Non-Consolidated"):
        x = one(r, lambda x: x.get("consolidated") == w and not str(x.get("xbrl") or "").endswith(".xml"))
        if x:
            c, b = api(x); j = json.loads(b); p(day, w, x["symbol"], c, {k: v for k, v in j.items() if not isinstance(v, (dict, list))}, {k: v for k, v in (j.get("resultsData2") or {}).items() if v not in (None, "")})
        x = one(r, lambda x: x.get("consolidated") == w and str(x.get("xbrl") or "").endswith(".xml"))
        if x:
            c, b = get(x["xbrl"]); end = dt.datetime.strptime(x["toDate"], "%d-%b-%Y").date(); p(day, w, x["symbol"], "xml", c, nq.quarter_lines(b, end)); c, b = api(x); j = json.loads(b); d = j.get("resultsData2") or {}; p("   same by api", {k: v for k, v in d.items() if v not in (None, "") and re.search("prof|pro_|minor|asso|eps|face|paid|share", k)})
for a, b in ((dt.date(2018, 5, 1), dt.date(2018, 5, 7)), (dt.date(2018, 5, 15), dt.date(2018, 5, 31)), (dt.date(2018, 6, 1), dt.date(2018, 6, 30)), (dt.date(2018, 4, 10), dt.date(2018, 4, 30)), (dt.date(2018, 5, 8), dt.date(2018, 5, 14))):
    c, body = get(f"{ex.API}{S}&from_date={a:%d-%m-%Y}&to_date={b:%d-%m-%Y}"); p(a, b, c, len(json.loads(body)) if c == 200 else None)
for s in ("INFY", "TATASTEEL", "HINDUNILVR"):
    c, body = get(f"{ex.API}{S}&symbol={s}"); r = json.loads(body); p(s, c, len(r), [(x["toDate"], x["consolidated"][:3], x["broadCastDate"], x["cumulative"][:3]) for x in r if x["toDate"][-4:] in ("2017", "2018")])
