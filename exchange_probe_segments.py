"""Temporary: do old results pages hold the profit, and how well does GDELT cover Indian companies. No prices, no returns."""
import csv, datetime as dt, io, json, re, zipfile
import exchange_probe as ep, nse_fundamental_load as nse, results_hold as rh
get = nse.make_get(ep.make_opener())
p = lambda *a: print("PROBE", *a)
for y in (2012, 2014, 2016, 2018, 2020, 2022, 2024):
    try:
        r = rh._ask(get, "corporates-financial-results?index=equities&period=Quarterly", dt.date(y, 8, 1), dt.date(y, 8, 7))
        big = [x for x in r if x.get("isin", "").startswith("INE")]
        p(y, "results", len(r), "with link", sum(str(x.get("resultDetailedDataLink") or "").startswith("http") for x in r), "with xbrl", sum(str(x.get("xbrl") or "").endswith(".xml") for x in r), sorted(big[0]))
        x = big[len(big) // 2]
        p(y, {k: x.get(k) for k in ("symbol", "broadCastDate", "exchdisstime", "fromDate", "toDate", "consolidated", "resultDetailedDataLink", "xbrl")})
        for link in (x.get("resultDetailedDataLink"), x.get("xbrl")):
            if str(link or "").startswith("http"):
                code, body = get(link); text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body.decode("utf-8", "replace")))
                at = [m.start() for m in re.finditer(r"net profit|profit after tax|profit.{0,12}for the period|ProfitLossForPeriod", body.decode("utf-8", "replace") if str(link).endswith("xml") else text, re.I)]
                src = body.decode("utf-8", "replace") if str(link).endswith("xml") else text
                p(y, code, len(body), "profit words", len(at), [src[a:a + 110] for a in at[:3]])
    except Exception as e: p(y, repr(e)[:200])
for day in ("20160810", "20200810", "20240808"):
    try:
        got = ep.fetch(ep.make_opener(), f"http://data.gdeltproject.org/gdeltv2/{day}060000.gkg.csv.zip", keep_body=True, timeout=60)
        p("gdelt", day, got.get("status"), got.get("error"), got.get("bytes"), got.get("redirect_to"))
        if got.get("body"):
            z = zipfile.ZipFile(io.BytesIO(got["body"])); lines = z.read(z.namelist()[0]).decode("utf-8", "replace").splitlines()
            india = [l.split("\t") for l in lines if re.search(r"economictimes|livemint|business-standard|moneycontrol|thehindubusinessline|financialexpress|ndtvprofit|bloombergquint", l.split("\t")[3] if l.count("\t") > 3 else "")]
            p("gdelt", day, "articles in 15 min", len(lines), "Indian business papers", len(india), "with title", sum("<PAGE_TITLE>" in "\t".join(x) for x in india), [(x[1], x[3], x[13][:80], (re.search("<PAGE_TITLE>(.*?)</", "\t".join(x)) or [None, None])[1]) for x in india[:4]])
    except Exception as e: p("gdelt", day, repr(e)[:200])
