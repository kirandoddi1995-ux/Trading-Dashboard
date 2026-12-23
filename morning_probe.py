"""Throwaway: shape of NSE's corporate-actions list (public exchange data)."""
import collections, datetime as dt, json, re, sys
import exchange_probe as ep, nse_fundamental_load as nfl
get = nfl.make_get(ep.make_opener()); today = dt.date.today(); B = "https://www.nseindia.in/api/corporates-corporateActions?index="
def ask(q):
    c, b = get(B + q)
    try: r = json.loads(b)
    except Exception: r = None
    return c, r if isinstance(r, list) else (r.get("data") if isinstance(r, dict) else None)
d = lambda n: (today + dt.timedelta(days=n)).strftime("%d-%m-%Y")
for q in ("equities", f"equities&from_date={d(-5)}&to_date={d(45)}", f"equities&from_date={d(-120)}&to_date={d(0)}", f"equities&from_date={d(-365)}&to_date={d(-300)}", f"sme&from_date={d(-5)}&to_date={d(45)}"):
    c, r = ask(q); print("Q", q, c, len(r or []))
    if not r: continue
    print(" fields", sorted(r[0])); ex = sorted(dt.datetime.strptime(x["exDate"], "%d-%b-%Y").date() for x in r if x.get("exDate") not in (None, "", "-")); print(" ex", ex[0], ex[-1], "noex", len(r) - len(ex), "series", collections.Counter(x.get("series") for x in r).most_common(6))
    kinds = collections.Counter(re.sub(r"[\d.,/:]+", "#", x.get("subject") or "") for x in r); print(" subjects", kinds.most_common(45))
    for x in r:
        if x.get("symbol") == "BOSCHLTD" or re.search(r"demerg|scheme|arrange|amalg|split|sub-div|bonus|right|capital red", x.get("subject") or "", re.I): print("  ", x.get("symbol"), x.get("isin"), x.get("exDate"), x.get("faceVal"), x.get("subject"))
