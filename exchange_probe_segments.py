"""Temporary: how well GDELT covers Indian companies. No prices, no returns."""
import io, re, zipfile
import exchange_probe as ep
p = lambda *a: print("PROBE", *a)
P = re.compile(r"economictimes|livemint|business-standard|moneycontrol|thehindubusinessline|financialexpress|ndtvprofit|bloombergquint|zeebiz|cnbctv18")
for y in (2015, 2017, 2019, 2021, 2023, 2024):
    for h in ("060000", "120000"):
        try:
            got = ep.fetch(ep.make_opener(), f"https://data.gdeltproject.org/gdeltv2/{y}0811{h}.gkg.csv.zip", keep_body=True, timeout=60)
            if not got.get("body"): p(y, h, got.get("status"), got.get("error"), got.get("redirect_to")); continue
            z = zipfile.ZipFile(io.BytesIO(got["body"])); rows = [l.split("\t") for l in z.read(z.namelist()[0]).decode("utf-8", "replace").splitlines()]
            india = [r for r in rows if len(r) > 26 and P.search(r[3])]
            p(y, h, "MB", round(got["bytes"] / 1e6, 1), "articles", len(rows), "Indian business", len(india), "titled", sum("<PAGE_TITLE>" in r[26] for r in india), [(r[3], r[13][:60], (re.search("<PAGE_TITLE>(.*?)</", r[26]) or [0, ""])[1][:80]) for r in india[:3]])
        except Exception as e: p(y, h, repr(e)[:200])
