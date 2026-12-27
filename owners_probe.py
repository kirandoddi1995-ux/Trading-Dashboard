"""The form of the exchange's new list of insiders' disclosures. Columns, words and counts; persons are not printed."""
import calendar
import collections
import json
import re

import exchange_extras as ex
import exchange_probe as ep
import nse_fundamental_load as nse

get = nse.make_get(ep.make_opener())
s, body = get("https://www.nseindia.com/dist/js/components/corporate-filing/csps/insider-trading-csp.js")
text = body.decode("utf-8", "replace")
print("js", s, len(text))
for m in list(re.finditer(r"pit-gg|corporates-pit", text))[:14]:
    print("   ", text[max(0, m.start() - 160):m.end() + 260].replace("\n", " "))
HIDE = re.compile(r"name|acq(?:uirer)?$|person(?!cat)|pan|remark|address", re.I)
for a, b in (("01-04-2026", "30-04-2026"), ("01-05-2026", "07-05-2026"), ("01-08-2026", "31-08-2026"), ("21-12-2026", "27-12-2026")):
    s, body = get(f"{ex.API}corporates-pit-gg?index=equities&from_date={a}&to_date={b}")
    try:
        d = json.loads(body, strict=False)
    except ValueError:
        print(a, b, s, len(body), body[:200])
        continue
    r = d if isinstance(d, list) else d.get("data") or []
    print(a, b, s, len(body), "type", type(d).__name__, list(d)[:6] if isinstance(d, dict) else "", "lines", len(r))
    if r:
        print("   first", {k: ("(hidden)" if HIDE.search(k) else str(v)[:46]) for k, v in r[0].items()})
        for k in r[0]:
            c = collections.Counter(str(x.get(k)) for x in r)
            if 1 < len(c) <= 40 or len(c) == 1:
                print("     ", k, [(w[:44], n) for w, n in c.most_common(18)])
