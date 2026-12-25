"""Temporary: does the results list's own detail answer hold for 2016 and 2020 to 2025, for banks and insurers too. No prices, no returns."""
import datetime as dt, json, re
from urllib.parse import quote
import exchange_probe as ep, exchange_extras as ex, nse_fundamental_load as nse
get = nse.make_get(ep.make_opener())
p = lambda *a: print("PROBE", *a)
S = "corporates-financial-results?index=equities&period=Quarterly"
def api(x):
    q = "&".join(f"{a}={quote(str(x.get(b) or ''))}" for a, b in (("params", "params"), ("seq_id", "seqNumber"), ("industry", "industry"), ("frOldNewFlag", "oldNewFlag"), ("ind", "indAs"), ("format", "format")))
    return get(f"{ex.API}corporates-financial-results-data?index=equities&{q}")
KEEP = ("re_con_pro_loss", "re_net_profit", "re_minority_int", "re_minority", "re_basic_eps_for_cont_dic_opr", "re_basic_eps", "re_face_val", "re_pdup")
for s in ("SBIN", "HDFCBANK", "SBILIFE", "ICICIGI", "RELIANCE", "BAJFINANCE", "TATAMOTORS"):
    c, body = get(f"{ex.API}{S}&symbol={s}"); rows = json.loads(body)
    p(s, len(rows), "first", rows[-1].get("toDate"), "last", rows[0].get("toDate"))
    for end in ("30-Jun-2013", "30-Jun-2016", "30-Jun-2020", "30-Jun-2022", "30-Jun-2024", "31-Dec-2024"):
        for x in [x for x in rows if x["toDate"] == end][:3]:
            c, b = api(x)
            try: j = json.loads(b)
            except ValueError: p("  ", end, c, b[:80]); continue
            d = j.get("resultsData2") or {}
            v = None
            if str(x.get("xbrl") or "").endswith(".xml"):
                _, f = get(x["xbrl"]); v = [(m[0].decode(), m[1].decode(), m[2].decode()) for m in re.findall(rb"<[\w-]+:((?:ProfitLossForPeriod|ProfitOrLossAttributableToOwnersOfParent|ProfitLossForThePeriod|ProfitLossAfterTax\w*)) [^>]*contextRef=\"(\w+)\"[^>]*>([-\d.]+)<", f)][:5]
            p("  ", end, x["consolidated"][:3], x["bank"], x["seqNumber"], c, "fields", len(d), {k: d.get(k) for k in KEEP if d.get(k) is not None}, {k: v2 for k, v2 in d.items() if v2 not in (None, "", "-") and re.search("prof|pat|pro_l|minor", k) and k not in KEEP} if "re_net_profit" not in d or d.get("re_net_profit") is None else "", "xml", v)
