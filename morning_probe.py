"""Throwaway: how many alerts would the rule have given on real days (counts only: no names, no prices, no results)."""
import collections, datetime as dt, os, time
import fundamental_load as fl, intraday_view as iv, nse_industry, opening_range as orb, share_codes, shortlist_alerts as sa, run_failure_alert as phone
repo = fl.Db(os.environ["DATABASE_URL"]); token = os.environ["UPSTOX_ANALYTICS_TOKEN"].strip()
now = dt.datetime.now(iv.IST); today = dt.date(2026, 12, 23)
keys = {s: "NSE_EQ|" + m["isin"] for s, m in share_codes.current(nse_industry.members(), share_codes.read(repo, today)).items()}
lists = sa.read_lists(repo, today); wanted = sa.names(lists, today)
print("P lists", {k: (str(d), len(m)) for k, (d, m) in lists.items()}, "stocks x direction", len(wanted), "with a code", sum(s in keys for s, _ in wanted))
sample = None
for day in (today, dt.date(2026, 12, 22), dt.date(2026, 12, 21), dt.date(2026, 12, 18)):
    count, hours, bad = collections.Counter(), collections.Counter(), 0
    for (symbol, side), where in wanted.items():
        if symbol not in keys: continue
        try:
            bars = orb.fetch_minutes(None, token, keys[symbol], day, now=now); time.sleep(0.25)
            edge = orb.replay(bars, 15)
        except Exception as e: bad += 1; print("P bad", type(e).__name__); continue
        st = sa.Stock(symbol, side, where, edge["high"] if side > 0 else edge["low"])
        typical = (bars["High"] + bars["Low"] + bars["Close"]) / 3
        vwap, vol = (typical * bars["Volume"]).cumsum() / bars["Volume"].cumsum(), bars["Volume"].cumsum()
        for t in bars.index:
            at = (t + dt.timedelta(minutes=1)).to_pydatetime().replace(tzinfo=iv.IST)
            if not sa.FROM <= at.time() < sa.UNTIL: continue
            for e in sa.step(st, {"last": float(bars.at[t, "Close"]), "vwap": float(vwap[t]), "volume": float(vol[t])}, at):
                count[e["line"]] += 1; hours[e["at"].hour] += 1; sample = sample or e
    print("P", day, dict(count), "by hour", dict(sorted(hours.items())), "bad", bad)
if sample:
    words = "TEST of the new shortlist alerts, made from today's prices after the close:\n\n" + sa.text(sample) + "\n\n" + sa.NOTE
    print("P phone", phone.send_text(os.environ, words))
