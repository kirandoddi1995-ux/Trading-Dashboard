"""Do the exchange's lists of renamed, SME and newly listed companies explain every unknown name? Names and counts only."""
import collections
import datetime as dt
import io
from pathlib import Path

import pandas as pd

import exchange_probe as ep
import month_model as mm
import nse_fundamental_load as nse
import owner_trades as ot
import results_hold as rh

companies, t = mm.tables(Path("old_days"))
get = nse.make_get(ep.make_opener())
lists = {}
for key, url in {"renamed": "https://nsearchives.nseindia.com/content/equities/symbolchange.csv", "sme": "https://nsearchives.nseindia.com/emerge/corporates/content/SME_EQUITY_L.csv", "main": "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"}.items():
    status, body = get(url)
    print(key, status, len(body), body[:260])
    try:
        lists[key] = pd.read_csv(io.BytesIO(body), header=None if key == "renamed" else 0, encoding="latin-1", skipinitialspace=True)
        print("   ", lists[key].shape, list(lists[key].columns), lists[key].tail(2).values.tolist())
    except Exception as exc:
        print("   ", type(exc).__name__, exc)
rows = []
for first, last in ((dt.date(2016, 2, 1), dt.date(2016, 3, 31)), (dt.date(2021, 1, 1), dt.date(2021, 9, 30)), (dt.date(2023, 1, 1), dt.date(2025, 1, 31))):
    rows += [r for a, b in rh._pieces(first, last, 7) for r in ot.asked(get, a, b)]
found, _ = ot.trades(rows)
who = [companies.find({"symbol": s, "day": str(a.date())}) for s, a in zip(found["symbol"], found["at"])]
lost = found[[w is None for w in who]]
name = {r["symbol"]: r.get("company") for r in rows if r.get("symbol")}
ren = lists["renamed"]
old = {str(r[2]).strip(): (str(r[1]).strip(), str(r[3]).strip()) for r in ren.itertuples(index=False)} if "renamed" in lists else {}
sme = set(lists["sme"].iloc[:, 0].astype(str).str.strip()) if "sme" in lists else set()
main = {str(a).strip(): str(b).strip() for a, b in lists["main"].iloc[:, [0, 3]].itertuples(index=False)} if "main" in lists else {}


def why(s):
    seen, x = set(), s
    while x in old and x not in seen:
        seen.add(x)
        x = old[x][0]
        if x in companies.past:
            return "renamed, old name known"
    if s in sme or x in sme:
        return "sme today"
    if s in main:
        return "main board, listed " + ("after the files" if pd.to_datetime(main[s], format="%d-%b-%Y") > pd.Timestamp("2025-03-07") else "BEFORE")
    return "not explained"


kind = lost["symbol"].map(why)
print("trades", len(found), "lost", len(lost), kind.value_counts().to_dict())
for k in sorted(set(kind)):
    c = collections.Counter(lost["symbol"][kind == k])
    print(k, len(c), [(s, n, old.get(s, main.get(s)), str(name[s])[:24]) for s, n in c.most_common(40 if "sme" not in k else 5)])
