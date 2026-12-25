"""Temporary: how far back the free files go."""
import collections, csv, io, json, zipfile
import datetime as dt
import exchange_probe as ep
import nse_fundamental_load as nse
get = nse.make_get(ep.make_opener())
A, B = "https://www.nseindia.in/api/", "https://nsearchives.nseindia.com/"
p = lambda *a: print("PROBE", *a)
for y, m, d in ((2008, 6, 10), (2009, 6, 10), (2010, 6, 10), (2011, 3, 10), (2011, 6, 10), (2011, 9, 12), (2012, 6, 12), (2014, 6, 10), (2016, 6, 10), (2020, 6, 10), (2024, 9, 10)):
    day = dt.date(y, m, d)
    if day < dt.date(2024, 7, 1):
        code, body = get(f"{B}content/historical/EQUITIES/{y}/{day:%b}/cm{day:%d%b%Y}bhav.csv.zip".replace(f"/{day:%b}/", f"/{day:%b}/".upper()).replace(f"cm{day:%d%b%Y}", f"cm{day:%d%b%Y}".replace(f"{day:%b}", f"{day:%b}".upper())))
        if code == 200:
            z = zipfile.ZipFile(io.BytesIO(body)); rows = list(csv.DictReader(io.StringIO(z.read(z.namelist()[0]).decode())))
            eq = [r for r in rows if r["SERIES"].strip() == "EQ"]
            p("cm", day, len(eq), list(rows[0]), collections.Counter((r.get("ISIN") or "none")[:3] for r in eq).most_common(3), next(r for r in eq if r["SYMBOL"] == "RELIANCE"))
        else: p("cm", day, code)
    for name in (f"archives/equities/mto/MTO_{day:%d%m%Y}.DAT", f"products/content/sec_bhavdata_full_{day:%d%m%Y}.csv"):
        code, body = get(B + name); p(name, code, len(body), body[:330] if code == 200 else "")
for y in (2009, 2010, 2011, 2012, 2014, 2016):
    a, b = dt.date(y, 5, 1), dt.date(y, 5, 28)
    for path in ("corporates-corporateActions?index=equities", "corporate-announcements?index=equities", "corporate-board-meetings?index=equities", "corporates-financial-results?index=equities&period=Quarterly", "corporates-financial-results?index=equities&period=Annual"):
        try:
            code, body = get(f"{A}{path}&from_date={a:%d-%m-%Y}&to_date={b:%d-%m-%Y}"); j = json.loads(body) if code == 200 else []
            p(y, path, code, len(j), json.dumps(j[len(j)//2])[:700] if j else "")
        except Exception as e: p(y, path, repr(e)[:100])
