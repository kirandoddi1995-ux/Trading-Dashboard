"""Throwaway: units of the integrated filings (attribute names, rounding words, number of digits; no figures)."""
import collections, json, math, re, urllib.parse
import exchange_probe as ep, nse_fundamental_load as nfl, nse_xbrl as nx
get = nfl.make_get(ep.make_opener()); A = "https://www.nseindia.in/api/"
for s in ("TCS", "HDFCBANK", "BAJFINANCE", "SBILIFE", "ICICIGI", "ABB", "DIXON", "MRF"):
    d = json.loads(get(f"{A}integrated-filing-results?type=Integrated%20Filing-%20Financials&page=1&size=40&symbol={urllib.parse.quote(s, safe='')}")[1])["data"]
    for x in (d[0], d[-1]):
        xml = get(x["xbrl"])[1].decode("utf-8", "replace"); i = nx.parse_instance(xml.encode())
        print("P", s, x["qe_Date"], x["consolidated"], "round words", re.findall(r"<[\w-]+:(\w*(?:[Rr]ound|Denomin|Level)\w*)[^>]*>([^<]{0,40})<", xml)[:4], "decimals", collections.Counter(re.findall(r'decimals="([^"]*)"', xml)).most_common(4), "units", collections.Counter(re.findall(r'unitRef="([^"]*)"', xml)).most_common(4))
        q = {n: v for n, c, v in i.facts if c == "OneD"}
        print("P   digits", {k: (len(str(int(abs(q[k])))) if k in q else None) for k in ("Income", "RevenueFromOperations", "InterestEarned", "ProfitLossForPeriod", "ProfitLossForThePeriod")}, sorted(n for n in q if re.search(r"^(Total)?(Income|Revenue|Premium|ProfitLoss|GrossPremium|NetPremium|.*AfterTax)", n))[:16])
