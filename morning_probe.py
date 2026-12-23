"""Throwaway: the corrected loader on real files (ratios only, no figures)."""
import collections, statistics, urllib.parse
import exchange_probe as ep, nse_fundamental_load as nfl, nse_industry, nse_quarterly_load as q
get = nfl.make_get(ep.make_opener()); K = q.KINDS["results"]
S = ["ADANIPORTS", "ATUL", "BALKRISIND", "TATAPOWER", "ICICIBANK", "MRF", "IRCTC"] + sorted(nse_industry.members())[3::11]
t = collections.Counter()
for s in S:
    try: fs = K.listed(get(K.address + urllib.parse.quote(s, safe=""))[1])
    except Exception as e: print("P", s, type(e).__name__); continue
    got = []
    for f in fs[:5]:
        r = q.quarter_lines(get(f.url)[1], f.end)
        k = "none" if r is None else "blank" if "net_profit" not in r else "profit"
        t[k] += 1
        if k == "profit" and abs(r.get("eps") or 0) >= 0.1: got.append((f.end, r["net_profit"] / r["eps"]))
        elif k != "profit": print("P", s, f.end, k)
    if len(got) > 2:
        m = statistics.median(v for _, v in got)
        for e, v in got:
            if abs(v / m - 1) > 0.15: t["off"] += 1; print("P off", s, e, round(v / m, 3))
print("P", len(S), t)
