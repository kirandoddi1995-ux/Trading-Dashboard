"""Throwaway: names of the facts banks, lenders and insurers file for the year (names and checks only)."""
import urllib.parse, collections
import exchange_probe as ep, nse_fundamental_load as nfl, nse_quarterly_load as q, nse_xbrl as nx
get = nfl.make_get(ep.make_opener()); K = q.KINDS["results"]
G = {"BANK": ["HDFCBANK", "SBIN", "AUBANK", "FEDERALBNK", "CENTRALBK"], "LENDER": ["BAJFINANCE", "RECLTD", "LICHSGFIN", "CHOLAFIN", "360ONE"], "GENERAL": ["STARHEALTH", "ICICIGI"], "LIFE": ["SBILIFE", "HDFCLIFE", "LICI"]}
for g, S in G.items():
    y, a = collections.Counter(), collections.Counter()
    for s in S:
        for f in [f for f in K.listed(get(K.address + urllib.parse.quote(s, safe=""))[1]) if f.end.month == 3][:1]:
            i = nx.parse_instance(get(f.url)[1])
            if i is None: print("P unreadable", s); continue
            yr = lambda b, e, x: e == f.end and b is not None and 350 <= (e - b).days <= 380
            at = lambda b, e, x: x == f.end
            p = lambda n, w: nx._pick(i, n, w)
            y.update({n for n, c, v in i.facts if (x := i.contexts.get(c)) and not x[3] and yr(*x[:3]) and "Classified" not in n and "Adjustments" not in n})
            a.update({n for n, c, v in i.facts if (x := i.contexts.get(c)) and not x[3] and at(*x[:3])})
            A = p("Assets", at); r = lambda n, w: None if not A or p(n, w) is None else round(p(n, w) / A, 4)
            print("P", g, s, f.basis[:4], {n: r(n, at) for n in ("CapitalAndLiabilities", "EquityAndLiabilities", "Advances", "Loans", "Deposits", "ReservesAndSurplus", "Capital", "Equity", "SourcesOfFunds")}, {n: r(n, yr) for n in ("Income", "InterestEarned", "InterestExpended", "OtherIncome", "OperatingExpenses", "FinanceCosts")},
                  "raw ratios", {n: p(n, yr) for n in ("PercentageOfGrossNpa", "PercentageOfNpa", "CET1Ratio", "ReturnOnAssets")}, {n: p(n, at) for n in ("PercentageOfGrossNpa", "PercentageOfNpa", "CET1Ratio")})
    for t, c in (("YEAR", y), ("AT", a)):
        w = [f"{n}:{k}" for n, k in c.most_common()]
        for j in range(0, len(w), 25): print("P", g, t, w[j:j+25])
