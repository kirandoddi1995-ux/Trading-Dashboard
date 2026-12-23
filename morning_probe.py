"""Throwaway: which facts March filings hold for the year (names and presence only, no figures)."""
import collections, datetime as dt, urllib.parse
import exchange_probe as ep, nse_fundamental_load as nfl, nse_industry, nse_quarterly_load as q, nse_xbrl as nx
get = nfl.make_get(ep.make_opener()); K = q.KINDS["results"]; M = nse_industry.members()
fin = sorted(s for s in M if M[s]["industry"] == "Financial Services")
S = fin[::6] + sorted(set(M) - set(fin))[5::20]
names = {}; per = collections.Counter()
for s in S:
    try: fs = [f for f in K.listed(get(K.address + urllib.parse.quote(s, safe=""))[1]) if f.end.month == 3]
    except Exception as e: print("P", s, type(e).__name__); continue
    for f in fs[:1]:
        i = nx.parse_instance(get(f.url)[1])
        if i is None: print("P unreadable", s); continue
        year = {n for n, c, v in i.facts if (x := i.contexts.get(c)) and not x[3] and x[1] == f.end and x[0] and 355 <= (x[1]-x[0]).days <= 370}
        at = {n for n, c, v in i.facts if (x := i.contexts.get(c)) and not x[3] and x[2] == f.end}
        kind = "bank" if "InterestEarned" in year else "insurer" if any("Premium" in n for n in year) else "nbfc" if s in fin else "company"
        per[kind] += 1; names.setdefault(kind, (collections.Counter(), collections.Counter()))
        names[kind][0].update(year); names[kind][1].update(at)
        a, e = nx._pick(i, "Assets", lambda x, y, z: z == f.end), nx._pick(i, "EquityAndLiabilities", lambda x, y, z: z == f.end)
        print("P", s, kind, f.end, f.basis[:4], len(year), len(at), "bal", None if not a or not e else round(a/e, 4), "own basis files", len(fs))
print("P", per)
for k, (y, a) in names.items():
    print("P YEAR", k, [f"{n}:{c}" for n, c in y.most_common(75)]); print("P AT", k, [f"{n}:{c}" for n, c in a.most_common(70)])
