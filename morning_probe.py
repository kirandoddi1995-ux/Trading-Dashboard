"""Throwaway: the annual reader on real March files (ratios and counts only)."""
import collections, urllib.parse
import exchange_probe as ep, nse_fundamental_load as nfl, nse_industry, nse_quarterly_load as q
get = nfl.make_get(ep.make_opener()); K = q.KINDS["annual"]; M = nse_industry.members(); fin = sorted(s for s in M if M[s]["industry"] == "Financial Services")
S = ["BALKRISIND", "DIXON", "HDFCBANK", "SBIN", "AUBANK", "FEDERALBNK", "BAJFINANCE", "CHOLAFIN", "RECLTD", "BSE", "ICICIAMC"] + fin[1::5] + sorted(set(M) - set(fin))[2::14]
t = collections.Counter()
for s in dict.fromkeys(S):
    try: fs = K.listed(get(K.address + urllib.parse.quote(s, safe=""))[1])
    except Exception as e: print("P", s, type(e).__name__); continue
    for f in fs:
        o = q.year_statements(get(f.url)[1], f.end)
        if o is None: t["none"] += 1; print("P none", s, f.end, f.basis); continue
        if not o: t["insurer"] += 1; continue
        m = o.get("bank") or o["profit-loss"]; k = "company" if "bank" not in o else {0: "bank", 1: "lender", 2: "other"}[m["kind"]]
        t[k] += 1; t[k + (" checked" if "net_profit_checked" in m else " unchecked" if "net_profit" in m else " NO PROFIT")] += 1
        if k != "company":
            a = m["total_assets"]; nii = m["interest_earned"] - m["interest_expended"]
            print("P", s, f.end.year, k, "nim", round(100*nii/a, 2), "c/i", round(100*m["opex"]/(nii+m["other_income"]), 1), "roe", round(100*m.get("net_profit", 0)/m["equity"], 1), "lev", round(a/m["equity"], 1), "gnpa%", round(100*m["gnpa"]/m["gross_advances"], 2) if "gnpa" in m else None, "cet1", m.get("cet1"))
print("P", t)
