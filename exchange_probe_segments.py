"""Temporary: which kinds of company announcements NSE names, and how clear they are. Public texts only, no prices."""
import collections, datetime as dt, re
import exchange_probe as ep, nse_fundamental_load as nse, results_hold as rh
get = nse.make_get(ep.make_opener())
p = lambda *a: print("PROBE", *a)
rows = []
for a, b in rh._pieces(dt.date(2026, 11, 25), dt.date(2026, 12, 25), 5): rows += rh._ask(get, "corporate-announcements?index=equities", a, b)
c = collections.Counter(str(r.get("desc")) for r in rows); p("rows", len(rows), "kinds", len(c), "keys", sorted(rows[0]))
p("KINDS", c.most_common(140))
W = re.compile(r"rating|auditor|resign|order|default|fraud|litigation|penalt|pledge|encumb|insolv|suspen|search|raid|clarif|spurt|movement|delay|qualified|forensic|tax", re.I)
seen = collections.Counter()
for r in rows:
    d = str(r.get("desc"))
    if W.search(d) and seen[d] < 4: seen[d] += 1; p("SAMPLE", d, "|", r.get("symbol"), r.get("an_dt"), "|", str(r.get("attchmntText"))[:260])
