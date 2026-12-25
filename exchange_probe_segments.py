"""Temporary: what a week of announcements is like, by year."""
import datetime as dt
from collections import Counter
import exchange_probe as ep, nse_fundamental_load as nse, results_hold as rh
get = nse.make_get(ep.make_opener())
for y in (2012, 2014, 2016, 2018, 2020, 2022, 2024):
    r = rh._ask(get, "corporate-announcements?index=equities", dt.date(y,5,14), dt.date(y,5,20))
    n = [len(str(x.get("attchmntText") or "")) for x in r]
    print("PROBE", y, len(r), "isin", sum(bool(x.get("sm_isin")) for x in r), "median", sorted(n)[len(n)//2], "over1500", sum(k > 1500 for k in n), Counter(x.get("desc") for x in r).most_common(5), str(r[len(r)//3].get("attchmntText"))[:200])
