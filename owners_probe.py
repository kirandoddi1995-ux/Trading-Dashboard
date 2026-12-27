"""Form of the insiders' disclosures: first month, limits of one answer, words used. No prices."""
import calendar
import collections
import json

import exchange_probe as ep
import nse_fundamental_load as nse

get = nse.make_get(ep.make_opener())


def rows(a, b):
    status, body = get(f"https://www.nseindia.com/api/corporates-pit?index=equities&from_date={a}&to_date={b}")
    if status != 200:
        return []
    d = json.loads(body, strict=False)
    return d if isinstance(d, list) else d.get("data") or []


for y, m in [(2015, 5), (2015, 9), (2015, 10), (2015, 11), (2015, 12), (2016, 1), (2016, 2), (2016, 3)]:
    print("start", y, m, len(rows(f"01-{m:02d}-{y}", f"{calendar.monthrange(y, m)[1]}-{m:02d}-{y}")))
whole = rows("01-08-2018", "31-08-2018")
parts = [rows(f"{a:02d}-08-2018", f"{b:02d}-08-2018") for a, b in ((1, 7), (8, 14), (15, 21), (22, 31))]
print("cap?", len(whole), [len(p) for p in parts], len({json.dumps(r, sort_keys=True) for p in parts for r in p}))
who, how, kind, what, n, dup, late = (collections.Counter() for _ in range(7))
for y in range(2016, 2025):
    for m in (3, 9):
        r = rows(f"01-{m:02d}-{y}", f"{calendar.monthrange(y, m)[1]}-{m:02d}-{y}")
        n[y] += len(r)
        who.update((y, x.get("personCategory")) for x in r)
        how.update(x.get("acqMode") for x in r)
        kind.update(x.get("tdpTransactionType") for x in r)
        what.update(x.get("secType") for x in r)
        pro = [x for x in r if str(x.get("personCategory")).startswith("Promoter") and x.get("acqMode") in ("Market Purchase", "Market Sale")]
        keys = collections.Counter((x["symbol"], x["acqName"], x["secAcq"], x["acqfromDt"], x["acqtoDt"], x["acqMode"]) for x in pro)
        dup[y] += sum(v - 1 for v in keys.values())
        late[y] += len(pro)
        both = collections.Counter((x["acqMode"], x["tdpTransactionType"]) for x in pro)
        print(y, m, len(r), "promoter market", len(pro), "stocks buying", len({x["symbol"] for x in pro if x["acqMode"] == "Market Purchase"}), "selling", len({x["symbol"] for x in pro if x["acqMode"] == "Market Sale"}), dict(both), "no quantity", sum(not str(x["secAcq"]).replace(".", "").isdigit() for x in pro))
print("repeats of all", dict(dup), dict(late))
print("how", how.most_common(20))
print("what", what.most_common(12))
print("who 2016", [(k[1], v) for k, v in who.items() if k[0] == 2016])
print("who 2024", [(k[1], v) for k, v in who.items() if k[0] == 2024])
