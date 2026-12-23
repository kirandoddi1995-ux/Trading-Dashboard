"""Throwaway: the new corporate-actions parser against NSE's real answers (counts and public wording only)."""
import collections, datetime as dt, json, re
import exchange_extras as ex, exchange_daily as ed, ex_date_adjuster as adj, exchange_probe as ep, nse_fundamental_load as nfl
get = nfl.make_get(ep.make_opener()); now = dt.datetime.now(dt.timezone.utc); today = now.astimezone(ed.IST).date()
odd = collections.Counter(); kinds = collections.Counter()
for _, url, parse in ex.actions_plan(today, 6, observed_at=now):
    code, body = get(url)
    try: rows = parse(body)
    except ed.FactError as e: print("P", url[-45:], code, "REFUSED", e); continue
    ev = [r for r in rows if r["symbol"] != "*"]; print("P", url[-45:], code, len(body), "rows", len(ev), min(r["trade_date"] for r in ev), max(r["trade_date"] for r in ev), "json", len(json.dumps(rows, default=str)), "cal", [r["value"] for r in rows if r["symbol"] == "*"])
    for r in ev:
        p = adj.parse_purpose(r["key"]); kinds[p["kind"] if p else "NONE"] += 1
        if not p: odd[re.sub(r"[\d.,:]+", "#", r["key"])[:90]] += 1
    print("P bosch", [(str(r["trade_date"]), r["key"][:60]) for r in ev if r["symbol"] == "BOSCHLTD"][-4:])
print("P", kinds); print("P", odd.most_common(60))
