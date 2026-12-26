"""Read-only probe (side branch only): how far back NSE's end-of-day F&O files go, what they hold, and for how many stocks an at-the-money pair was traded. Prints counts and column names, never a price."""
import csv
import datetime as dt
import io
import json
import time
import zipfile
from collections import Counter, defaultdict

import exchange_probe as ep

OLD = "https://nsearchives.nseindia.com/content/historical/DERIVATIVES/{y}/{m}/fo{d}bhav.csv.zip"
NEW = "https://nsearchives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_{d:%Y%m%d}_F_0000.csv.zip"
OLD_KEYS = {"kind": "INSTRUMENT", "s": "SYMBOL", "x": "EXPIRY_DT", "k": "STRIKE_PR", "t": "OPTION_TYP", "c": "CLOSE", "st": "SETTLE_PR", "v": "CONTRACTS"}
NEW_KEYS = {"kind": "FinInstrmTp", "s": "TckrSymb", "x": "FininstrmActlXpryDt", "k": "StrkPric", "t": "OptnTp", "c": "ClsPric", "st": "SttlmPric", "v": "TtlTradgVol"}


def number(x):
    """A float, -1 when unreadable."""
    try:
        return float(x or 0)
    except ValueError:
        return -1.0


def share(rows, test):
    """The share of rows that pass."""
    return round(sum(map(test, rows)) / max(len(rows), 1), 3)


def look(day, opener):
    """One day's file, in counts."""
    new = day >= dt.date(2024, 7, 8)
    url = NEW.format(d=day) if new else OLD.format(y=day.year, m=f"{day:%b}".upper(), d=f"{day:%d%b%Y}".upper())
    began = time.time()
    got = ep.fetch(opener, url, referer=ep.NSE_HOME, timeout=60, keep_body=True)
    body = got.pop("body", b"")
    out = {"day": str(day), "status": got["status"], "error": got.get("error"), "kb": len(body) // 1024, "s": round(time.time() - began, 1)}
    if body[:2] != b"PK":
        return out
    z = zipfile.ZipFile(io.BytesIO(body))
    rows = list(csv.DictReader(io.StringIO(z.read(z.namelist()[0]).decode("utf-8-sig", "replace"))))
    out |= {"header": [h for h in rows[0] if h], "rows": len(rows)}
    k = NEW_KEYS if new else OLD_KEYS
    date = dt.date.fromisoformat if new else (lambda x: dt.datetime.strptime(x.strip().title(), "%d-%b-%Y").date())
    out["kinds"] = dict(Counter(r[k["kind"]].strip() for r in rows))
    out["types"] = dict(Counter((r[k["t"]] or "").strip() for r in rows))
    options = [r for r in rows if r[k["kind"]].strip() in ("OPTSTK", "STO")]
    futures = {(r[k["s"]].strip(), date(r[k["x"]])): number(r[k["st"]]) for r in rows if r[k["kind"]].strip() in ("FUTSTK", "STF")}
    traded = [r for r in options if number(r[k["v"]]) > 0]
    silent = [r for r in options if number(r[k["v"]]) == 0]
    same = lambda r: abs(number(r[k["c"]]) - number(r[k["st"]])) < 0.011
    out |= {"stock_futures": len({s for s, _ in futures}), "option_stocks": len({r[k["s"]].strip() for r in options}), "traded_share": share(options, lambda r: number(r[k["v"]]) > 0), "settle_is_close_traded": share(traded, same),
            "settle_is_close_silent": share(silent, same), "expiries": len({date(r[k["x"]]) for r in options})}
    by = defaultdict(lambda: defaultdict(dict))
    for r in traded:
        by[r[k["s"]].strip(), date(r[k["x"]])][number(r[k["k"]])][(r[k["t"]] or "").strip()[:1]] = True
    for least in (1, 7):
        which = Counter()
        for s in {a for a, _ in by}:
            for i, e in enumerate(sorted(e for a, e in by if a == s and (e - day).days >= least and futures.get((s, e), 0) > 0)):
                forward = futures[s, e]
                pairs = [q for q, v in by[s, e].items() if len(v) == 2]
                if pairs and min(abs(q / forward - 1) for q in pairs) <= 0.05:
                    which[i] += 1
                    break
        out[f"pairs_{least}d"] = sum(which.values())
        out[f"expiry_{least}d"] = dict(which)
    return out


def main():
    """A day of every half-year, and some special ones."""
    opener = ep.make_opener()
    ep.fetch(opener, ep.NSE_HOME)
    for d in [dt.date(y, m, 14) for y in range(2008, 2025) for m in (3, 9)] + [dt.date(2016, 1, 20), dt.date(2020, 3, 23), dt.date(2024, 7, 5), dt.date(2024, 7, 8), dt.date(2024, 12, 31)]:
        for _ in range(5):
            if d.weekday() < 5:
                found = look(d, opener)
                print(json.dumps(found), flush=True)
                time.sleep(0.4)
                if found.get("rows"):
                    break
            d += dt.timedelta(days=1)


main()
