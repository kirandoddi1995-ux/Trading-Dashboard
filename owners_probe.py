"""How far back do insiders' trades, institutions' holdings and index changes go? Counts and column names only; no prices."""
import collections
import io
import json
import re
import subprocess
import sys
import urllib.request

import exchange_probe as ep
import nse_fundamental_load as nse

subprocess.run([sys.executable, "-m", "pip", "install", "-q", "xlrd==2.0.1"], check=True)
import pandas as pd

opener = ep.make_opener()
get = nse.make_get(opener)


def rows(name, url):
    status, body = get(url)
    if status != 200:
        print(name, "status", status)
        return []
    data = json.loads(body)
    return data if isinstance(data, list) else data.get("data") or []


for y in (2014, 2015, 2016, 2018, 2020, 2022, 2024):
    r = rows(f"insiders {y}", f"https://www.nseindia.com/api/corporates-pit?index=equities&from_date=01-08-{y}&to_date=31-08-{y}")
    print("insiders", y, len(r), collections.Counter((str(x.get("personCategory"))[:22], str(x.get("acqMode"))[:22], x.get("tdpTransactionType")) for x in r).most_common(6))
    if y in (2016, 2024) and r:
        print("   ", {k: str(v)[:50] for k, v in r[0].items()})
base = "https://www.nseindia.com/api/corporate-share-holdings-master?index=equities"
for y, m in ((2015, 10), (2016, 1), (2016, 4), (2016, 10), (2017, 4), (2017, 10), (2018, 1), (2019, 1), (2021, 1), (2023, 1), (2025, 1)):
    r = rows(f"owners {y}-{m}", f"{base}&from_date=01-{m:02d}-{y}&to_date=28-{m:02d}-{y}")
    print("owners", y, m, len(r), "with a file", sum(not str(x.get("xbrl", "-")).endswith("/-") for x in r))
    f = next((x["xbrl"] for x in r if not str(x.get("xbrl", "-")).endswith("/-")), None)
    if f:
        f = f.replace("nseindia.in", "nseindia.com")
        for u in (f, f + ".xml") if not f.endswith(".xml") else (f,):
            s, b = get(u)
            print("   ", u[-45:], s, len(b), sorted({t.decode() for t in re.findall(rb"<[\w-]+:(\w*(?:Institution|Mutual|ForeignPortfolio)\w*)", b)})[:6], sorted({t.decode()[:60] for t in re.findall(rb'contextRef="(\w*(?:Institution|Mutual|ForeignPortfolio)\w*)"', b)})[:6])
with opener(urllib.request.Request("https://nsearchives.nseindia.com/content/indices/IndexInclExcl.xls", headers={"User-Agent": ep.UA}), 40) as r:
    book = pd.read_excel(io.BytesIO(r.read()), sheet_name=None, header=None)
for s, d in book.items():
    print("sheet", s, d.shape, [[str(v)[:28] for v in x] for x in d.iloc[[0, 1, 2, -2, -1]].values.tolist()] if any(w in s.lower() for w in ("50", "500", "nifty")) else "")
