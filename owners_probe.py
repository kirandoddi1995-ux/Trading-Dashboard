"""Which promoters' trades belong to no company of the price files, and why? Names and counts only; no prices."""
import collections
import datetime as dt
from pathlib import Path

import pandas as pd

import exchange_probe as ep
import month_model as mm
import nse_fundamental_load as nse
import owner_trades as ot
import results_hold as rh

companies, t = mm.tables(Path("old_days"))
get = nse.make_get(ep.make_opener())
print("price files", t["close"].index[0].date(), t["close"].index[-1].date(), "names", len(companies.past))
for first, last in ((dt.date(2021, 6, 1), dt.date(2021, 7, 31)), (dt.date(2024, 1, 1), dt.date(2024, 3, 31)), (dt.date(2024, 7, 1), dt.date(2024, 9, 30)), (dt.date(2025, 1, 1), dt.date(2025, 1, 31))):
    rows = [r for a, b in rh._pieces(first, last, 7) for r in ot.asked(get, a, b)]
    found, left = ot.trades(rows)
    name = {r["symbol"]: (r.get("company"), r.get("exchange")) for r in rows if r.get("symbol")}
    who = [companies.find({"symbol": s, "day": str(a.date())}) for s, a in zip(found["symbol"], found["at"])]
    lost = found[[w is None for w in who]]
    gone = found[[w is not None and w not in t["close"].columns for w in who]]
    many = collections.Counter(lost["symbol"])
    print(first, last, "lines", len(rows), "trades", len(found), "by month", found["at"].dt.to_period("M").astype(str).value_counts().sort_index().to_dict(), "unknown symbol", len(lost), "of", len(many), "symbols; known but without prices", len(gone), left)
    print("   on", collections.Counter(name[s][1] for s in many).most_common(5))
    print("   ", [(s, n, str(name[s][0])[:32]) for s, n in many.most_common(28)])
    kinds = collections.Counter(str(r.get("personCategory")) for r in rows if ot.text(r.get("acqMode")) in ("market purchase", "market sale"))
    print("   market trades by person", kinds.most_common(9))
