"""Throwaway: which quarters and elements the integrated filings hold (names, dates and counts; no figures)."""
import collections, json
import exchange_probe as ep, nse_fundamental_load as nfl, nse_xbrl as nx
get = nfl.make_get(ep.make_opener()); A = "https://www.nseindia.in/api/"
want = ("RevenueFromOperations", "Income", "ProfitBeforeTax", "ProfitLossForPeriod", "ProfitOrLossAttributableToOwnersOfParent", "OtherIncome", "FinanceCosts", "DepreciationDepletionAndAmortisationExpense", "InterestEarned", "ProfitLossForThePeriod", "InterestExpended", "ProfitLossAfterTaxesMinorityInterestAndShareOfProfitLossOfAssociates", "CashFlowsFromUsedInOperatingActivities", "Assets")
for s in ("TCS", "HDFCBANK", "BAJFINANCE", "SBILIFE", "TMPV", "ABB", "ICICIGI", "M&M", "VEDL"):
    import urllib.parse
    c, b = get(f"{A}integrated-filing-results?type=Integrated%20Filing-%20Financials&page=1&size=40&symbol={urllib.parse.quote(s, safe='')}")
    try: d = json.loads(b); print("P", s, c, {k: v for k, v in d.items() if k != "data"}); d = d["data"]
    except Exception as e: print("P", s, c, type(e).__name__, b[:60]); continue
    print("P  rows", collections.Counter((x["qe_Date"], x["consolidated"], x["type_Sub"], str(x["audited"])) for x in d).most_common(30))
    seen = 0
    for x in d[:1] + [y for y in d if str(y["qe_Date"]).startswith("31-MAR")][:1]:
        cc, xml = get(x["xbrl"]); i = nx.parse_instance(xml) if cc == 200 else None
        print("P  file", x["qe_Date"], x["consolidated"], x["xbrl"].rsplit("/", 1)[1][:30], cc, len(xml), "None" if i is None else "")
        if i:
            for cid, (a, e, inst, dim) in i.contexts.items():
                if not dim and (a or inst):
                    names = {n for n, k, _ in i.facts if k == cid}
                    if names: print("P    ", cid, a, e, inst, len(names), [w for w in want if w in names], sorted(n for n in names if "BasicEarn" in n)[:3])
            print("P    round", i.roundings[:4])
