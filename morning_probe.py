"""Throwaway: which profit figure fits the EPS (ratios only, no figures)."""
import collections, datetime as dt, json, urllib.parse
import exchange_probe as ep, nse_fundamental_load as nfl, nse_industry, nse_quarterly_load as q, nse_xbrl as nx
get = nfl.make_get(ep.make_opener()); K = q.KINDS["results"]
OWN, WHOLE, MIN = "ProfitOrLossAttributableToOwnersOfParent", ("ProfitLossForPeriod", "ProfitLossForThePeriod"), "ProfitOrLossAttributableToNonControllingInterests"
S = ["ADANIPORTS", "ATUL", "BALKRISIND", "HDFCBANK", "BAJFINANCE", "SBILIFE", "ICICIGI", "TCS", "RELIANCE"] + sorted(nse_industry.members())[7::14]
tally = collections.Counter(); names = collections.Counter()
for s in S:
    try: fs = K.listed(get(K.address + urllib.parse.quote(s, safe=""))[1])
    except Exception as e: print("P", s, type(e).__name__); continue
    for f in (fs if s in S[:3] else fs[:3]):
        i = nx.parse_instance(get(f.url)[1])
        if i is None: tally["unreadable"] += 1; continue
        w = lambda a, b, _: b == f.end and a is not None and 80 <= (b - a).days <= 100
        g = lambda n: nx._pick(i, n, w)
        for n, c, _ in i.facts:
            if "PaidUp" in n or "FaceValue" in n or "NonControlling" in n or n.startswith("ProfitOrLossAttrib") or "ComprehensiveIncomeForThePeriodAttrib" in n: names[(n, c)] += 1
        own, whole, minor, eps = g(OWN), next((v for v in map(g, WHOLE) if v is not None), None), g(MIN), nx._first(i, q.EPS, w)
        paid, face = g("PaidUpValueOfEquityShareCapital"), g("FaceValueOfEquityShareCapital")
        want = eps * paid / face if eps and paid and face else None
        r = lambda v: None if v is None or not want else round(v / want, 3)
        fit = lambda v: v is not None and want and abs(v / want - 1) <= 0.05
        rest = whole - minor if whole is not None and minor is not None else None
        k = ("no basis" if not want else "own" if fit(own) else "rest" if fit(rest) else "whole" if fit(whole) else "NONE") + (" (own absent)" if own is None else "")
        tally[k] += 1
        if not k.startswith("own") or s in S[:3]: print("P", s, f.end, f.basis[:4], k, "own", r(own), "whole", r(whole), "whole-minority", r(rest), "eps", bool(eps), "paid", bool(paid), "face", bool(face))
print("P", tally); print("P", names.most_common(30))
