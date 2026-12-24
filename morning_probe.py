"""Throwaway: why a live quote is called bad (yes/no and counts only, no prices)."""
import collections, datetime as dt, os, time
import intraday_view as iv, market_home as mh, nse_industry
M = nse_industry.members(); names = sorted(M)[:]; keys = {s: "NSE_EQ|" + M[s]["isin"] for s in names}
t = collections.Counter(); who = collections.defaultdict(set)
for turn in range(4):
    a = iv.fetch(os.environ["UPSTOX_ANALYTICS_TOKEN"], keys)
    if "error" in a: print("P", a["error"]); break
    day = dt.datetime.now(iv.IST).date()
    for s, q in a["quotes"].items():
        r = iv._figures(q, day)
        if r != "bad quote": t[r if isinstance(r, str) else "ok"] += 1; continue
        o = q.get("ohlc") or {}; f = lambda v: mh._finite(v)
        last, vwap, lo, hi, op, ch, vol = f(q.get("last_price")), f(q.get("average_price")), f(o.get("low")), f(o.get("high")), f(o.get("open")), f(q.get("net_change")), f(q.get("volume"))
        why = [w for w, bad in (("missing", None in (last, vwap, lo, hi, op, ch, vol)),) if bad]
        if not why:
            why = [w for w, bad in (("last above high", last > hi), ("last below low", last < lo), ("vwap above high", vwap > hi), ("vwap below low", vwap < lo), ("open outside", not lo <= op <= hi), ("zero", min(last, vwap, lo, hi, op, vol) <= 0)) if bad]
            by = max(last / hi - 1, lo / last - 1) * 1e4; why.append(f"by {'under 5' if by < 5 else 'under 20' if by < 20 else 'over 20'} bp")
        t[", ".join(why)] += 1; who[", ".join(why)].add(s)
    time.sleep(40)
print("P", dict(t)); [print("P", k, sorted(v)[:12]) for k, v in who.items()]
