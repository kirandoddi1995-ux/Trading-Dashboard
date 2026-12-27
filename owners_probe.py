"""How far back do the exchange's ownership filings and index changes go? Counts and column names only; no prices."""
import json
import re
import urllib.request

import exchange_probe as ep
import nse_fundamental_load as nse

opener = ep.make_opener()
get = nse.make_get(opener)
BASE = "https://www.nseindia.com/api/corporate-share-holdings-master?index=equities"
PAGE = "https://www.nseindia.com/companies-listing/corporate-filings-shareholding-pattern"


def show(name, url):
    try:
        body = get(url, PAGE) if get.__code__.co_argcount > 1 else get(url)
        text = body.decode("utf-8", "replace") if isinstance(body, bytes) else body if isinstance(body, str) else json.dumps(body)
        data = json.loads(text)
        rows = data if isinstance(data, list) else data.get("data", [])
        keys = sorted(rows[0]) if rows else []
        print(name, "rows", len(rows), "symbols", len({r.get("symbol") for r in rows}))
        if rows:
            print("   ", {k: str(rows[0][k])[:70] for k in keys})
    except Exception as exc:
        print(name, "ERROR", type(exc).__name__, str(exc)[:160])


for year in (2012, 2014, 2016, 2018, 2020, 2022, 2024, 2026):
    show(f"list {year}", f"{BASE}&from_date=01-07-{year}&to_date=31-07-{year}")
show("one company", f"{BASE}&symbol=RELIANCE")
for url in ("https://archives.nseindia.com/content/indices/IndexInclExcl.xls", "https://nsearchives.nseindia.com/content/indices/IndexInclExcl.xls"):
    try:
        with opener(urllib.request.Request(url, headers={"User-Agent": ep.UA}), 40) as r:
            body = r.read()
        print(url, r.status, len(body), body[:8])
        import io

        import pandas as pd
        try:
            sheets = pd.read_excel(io.BytesIO(body), sheet_name=None, header=None)
            for s, d in sheets.items():
                print("  sheet", s, d.shape, d.head(4).values.tolist(), d.tail(2).values.tolist())
        except Exception as exc:
            print("  not read as a table:", type(exc).__name__, str(exc)[:120], sorted(set(re.findall(rb"(?:19|20)\d\d", body)))[-3:])
    except Exception as exc:
        print(url, "ERROR", type(exc).__name__, str(exc)[:160])
