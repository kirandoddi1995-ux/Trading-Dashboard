"""Temporary: which free lists of ETFs, IPOs and currency futures answer from GitHub. Prints status, size and field names with one sample row of public data."""
import csv, io, json, zipfile
import datetime as dt
import exchange_probe as ep
import nse_fundamental_load as nse
get = nse.make_get(ep.make_opener())
A, B = "https://www.nseindia.in/api/", "https://nsearchives.nseindia.com/"
d = dt.date(2026, 12, 24)
urls = [A + p for p in ("etf", "ipo-current-issue", "all-upcoming-issues?category=ipo", "public-past-issues", "all-upcoming-issues?category=sme", "ipo-detail?symbol=TATACAP&series=EQ", "live-analysis-data-currency", "liveCurrencyDerivatives?index=currency_futures", "marketStatus")]
urls += [B + p.format(d=d) for p in ("content/cd/BhavCopy_NSE_CD_0_0_0_{d:%Y%m%d}_F_0000.csv.zip", "archives/cd/bhav/BhavCopy_NSE_CD_0_0_0_{d:%Y%m%d}_F_0000.csv.zip", "archives/cd/bhav/CD_Bhavcopy{d:%d%m%y}.zip", "content/cd/CD_NSE_FO_0_0_0_{d:%Y%m%d}_F_0000.csv.zip", "content/com/BhavCopy_NSE_CO_0_0_0_{d:%Y%m%d}_F_0000.csv.zip", "content/equities/eq_etfseclist.csv", "content/cm/BhavCopy_NSE_CM_0_0_0_{d:%Y%m%d}_F_0000.csv.zip", "content/ipo/IPO_BID_DETAILS.csv")]
for u in urls:
    code, body = get(u)
    out = {"url": u.split(".com/")[-1].split(".in/")[-1], "code": code, "bytes": len(body)}
    try:
        if u.endswith(".zip") and code == 200:
            z = zipfile.ZipFile(io.BytesIO(body)); rows = list(csv.DictReader(io.StringIO(z.read(z.namelist()[0]).decode("utf-8-sig"))))
            kinds = {}
            for r in rows: kinds.setdefault(r.get("FinInstrmTp"), r)
            out |= {"files": z.namelist(), "rows": len(rows), "one_per_kind": kinds}
        elif u.endswith(".csv") and code == 200:
            out["head"] = body[:500].decode("utf-8", "replace")
        elif code == 200:
            j = json.loads(body)
            out["type"] = type(j).__name__
            if isinstance(j, dict):
                out["keys"] = list(j)[:20]
                rows = next((v for v in j.values() if isinstance(v, list) and v), [])
            else: rows = j
            out |= {"rows": len(rows), "sample": rows[:2]}
    except Exception as e: out["error"] = repr(e)[:200]
    print("PROBE", json.dumps(out)[:2600])
