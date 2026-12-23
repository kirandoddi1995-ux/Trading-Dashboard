"""Throwaway: two ways to pick the owners' profit in a yearly file, judged against the stored yearly figures. Counts and yes/no only."""
import collections, os, urllib.parse, psycopg
import exchange_probe as ep, nse_fundamental_load as nfl, nse_industry, nse_quarterly_load as q, nse_xbrl as nx
get = nfl.make_get(ep.make_opener()); K = q.KINDS["annual"]
with psycopg.connect(os.environ["DATABASE_URL"]) as c:
    known = {(s, e): float(v) for s, e, v in c.execute("SELECT DISTINCT ON (symbol, period_end) symbol, period_end, lines->>'net_profit' FROM quant_app.fundamental_filings WHERE period_type='annual' AND source NOT LIKE 'nse-xbrl/%' AND basis='consolidated' AND lines ? 'net_profit' ORDER BY symbol, period_end, available_at DESC").fetchall()}
t = collections.Counter(); names = collections.defaultdict(list)
for s in sorted({s for s, _ in known}):
    try: fs = K.listed(get(K.address + urllib.parse.quote(s, safe=""))[1])[:1]
    except Exception as e: t["list failed"] += 1; continue
    for f in fs:
        try: inst = nx.parse_instance(get(f.url)[1])
        except Exception: t["file failed"] += 1; continue
        if inst is None or f.basis != "consolidated" or not known.get((s, f.end)): continue
        yr = lambda a, b, _i, e=f.end: b == e and a is not None and 350 <= (b - a).days <= 380
        p = lambda n: nx._pick(inst, n, yr)
        owners, whole, minority, paid, face, eps = p("ProfitOrLossAttributableToOwnersOfParent"), nx._first(inst, q.LINES["net_profit"][2:], yr), p("ProfitOrLossAttributableToNonControllingInterests"), p("PaidUpValueOfEquityShareCapital"), p("FaceValueOfEquityShareCapital"), nx._first(inst, q.EPS, yr)
        first = nx._first(inst, q.LINES["net_profit"], yr)
        if first is None: t["no profit"] += 1; continue
        now, fits = q._profit(inst, first * q.CRORE, eps, yr)
        ref = known[(s, f.end)]; ok = lambda v: abs(v / ref - 1) <= 0.02
        t["read"] += 1; t["now ok"] += ok(now) and fits is not False
        same = owners and whole is not None and minority is not None and abs(owners + minority - whole) <= 0.01 * abs(whole)
        t["identity holds"] += bool(same)
        want = eps * paid / face if eps and paid and face else None
        for lim in (0.15, 0.4):
            new = owners * q.CRORE if same and want and abs(owners / want - 1) <= lim else now
            t[f"new{lim} ok"] += ok(new) and (fits is not False or new != now)
            if abs(new - now) > 0.02 * abs(now): names[f"{lim} " + ("better" if ok(new) and not ok(now) else "worse" if ok(now) and not ok(new) else "neither")].append(s)
        if not ok(now): names["now differs"].append(s)
print("P", dict(t)); [print("P", k, v) for k, v in sorted(names.items())]
