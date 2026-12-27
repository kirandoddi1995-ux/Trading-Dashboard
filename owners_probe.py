"""Where does the list of insiders' disclosures end? Counts only."""
import calendar
import collections
import json
import re

import exchange_extras as ex
import exchange_probe as ep
import nse_fundamental_load as nse

get = nse.make_get(ep.make_opener())


def rows(url):
    status, body = get(url)
    try:
        d = json.loads(body, strict=False)
    except ValueError:
        return status, len(body), []
    return status, len(body), d if isinstance(d, list) else d.get("data") or []


for y, m in [(2025, 6), (2025, 12), *((2026, m) for m in range(1, 13))]:
    s, n, r = rows(f"{ex.API}corporates-pit?index=equities&from_date=01-{m:02d}-{y}&to_date={calendar.monthrange(y, m)[1]}-{m:02d}-{y}")
    pro = [x for x in r if str(x.get("personCategory")).casefold().startswith("promoter") and x.get("acqMode") in ("Market Purchase", "Market Sale")]
    print(y, m, s, n, "lines", len(r), "promoter market", len(pro), "last", max((x.get("date") or "" for x in r), key=lambda t: (t[7:11], t[3:6], t[:2]), default=None))
for a, b in (("21-12-2026", "27-12-2026"), ("14-12-2026", "20-12-2026"), ("20-12-2026", "26-12-2026"), ("24-12-2026", "24-12-2026")):
    for host in (ex.API, "https://www.nseindia.com/api/"):
        s, n, r = rows(f"{host}corporates-pit?index=equities&from_date={a}&to_date={b}")
        print(a, b, host[:28], s, n, len(r))
for path in ("corporates-pit?index=equities", "corporates-pit?", "corporates-pit?index=equities&symbol=RELIANCE", "corporates-pit?index=sme&from_date=01-12-2026&to_date=27-12-2026"):
    s, n, r = rows(ex.API + path)
    print(path, s, n, len(r), [x.get("date") for x in r[:3]])
for page in ("https://www.nseindia.in/companies-listing/corporate-filings-insider-trading", "https://www.nseindia.com/companies-listing/corporate-filings-insider-trading"):
    s, body = get(page)
    text = body.decode("utf-8", "replace")
    print(page[:60], s, len(body), sorted(set(re.findall(r"/api/[\w/-]*(?:pit|insider)[\w/?=&-]*|[\w./-]*insider[\w.-]*\.js|corporates-pit[\w-]*", text)))[:20])
