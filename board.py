"""The live board: what every stock does now, drawn so that it is understood at one look. Rows, labels and pictures; a description of what has happened, never a signal, a score or an order to buy.

Failure model (written before the code):
- Names and sectors come from files and a provider: every word is escaped before it becomes a part of the page.
- Colour alone must not carry a message: each figure has its sign or arrow, each bar its side, each label its words.
- The daily figures (`stock_facts`) can be missing, of another session or on another basis (a split today): then the columns that need them are blank for that stock, never wrong.
- "The gap is filled" needs a gap: under GAP % there is none to fill, and the box is blank.
- Rupees that flow "in" and "out" are a rough estimate: every share bought was sold by somebody. It weighs what was traded by where the price stands between the day's low and high, and the page says so.
- `st.html` throws every drawing (svg) out of a piece of page without a word (seen live on 30 December 2026): a drawing is handed over as a picture (`_image`), with its words beside it.
- One stock at +20% must not press all other bars flat: bars end at the figure of the 95th in a hundred, the number beside them is the true one.
"""
from __future__ import annotations

import base64
import datetime as dt
import html
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import pandas as pd

import intraday_view as iv
import stock_facts

UP, DOWN, INK, SOFT, LINE, CARD, MARK = "#4FC58F", "#F27A72", "#E9E5DA", "#A9B3AC", "#2B3834", "#141D1B", "#F0A93B"
OTHER = "No sector on file"
GAP, SAME, MUCH, NEAR_END, NEAR_YEAR, MIN_SECTOR = 0.1, 0.0005, 1.5, 98.0, 2.0, 3
ZONES = ("below S2", "S2 to S1", "S1 to pivot", "pivot to R1", "R1 to R2", "above R2")
FIGURES = ["stock", "sector", "price", "open", "high", "low", "change", "gap", "filled", "place", "busy", "crore", "rsi", "line", "S2", "S1", "P", "R1", "R2", "zone", "from50", "from200", "year", "high_before", "low_before", "rsi15", "rsi60", "from1015", "from1445", "first_high", "first_low", "money"]
WHOLE = 0.8          # of the stocks must have their money counted by the minute, or the rougher estimate serves all


def rows(quotes: Mapping[str, Mapping[str, Any]], stocks: Sequence[str], normal: Mapping[str, float], industry: Mapping[str, str], facts: Mapping[str, Mapping[str, Any]], day: dt.date, quarters: Mapping[str, Mapping[str, Any]] | None = None) -> tuple[pd.DataFrame, dict[str, list[str]]]:
    """(one row a stock by name, {why: stocks left out}). `place` is 0 at the day's low and 100 at its high; `year` says "new high", "new low" or "near high". `quarters`: `day_minutes.figures`."""
    table, left_out = iv.table(quotes, stocks, normal, day)
    out = []
    for r in table.to_dict("records"):
        f = iv._figures(quotes[r["stock"]], day)
        gap, before = r["gap %"], f["before"]
        row = dict.fromkeys(FIGURES) | {"stock": r["stock"], "sector": industry.get(r["stock"], OTHER), "price": f["last"], "open": f["open"], "high": f["high"], "low": f["low"], "change": r["change %"], "gap": gap,
                                        "filled": None if abs(gap) < GAP else bool(f["low"] <= before if gap > 0 else f["high"] >= before), "place": r["price in range"], "busy": r["busy"], "crore": r["traded crore"]}
        if short := (quarters or {}).get(r["stock"]):
            row |= {k: short[k] for k in ("rsi15", "rsi60", "from1015", "from1445", "money")} | dict(zip(("first_high", "first_low"), short["first"] or (None, None), strict=True))
        fact = facts.get(r["stock"])
        if fact and stock_facts.fits(fact, before):
            p, width = (fact["h"] + fact["l"] + fact["c"]) / 3.0, fact["h"] - fact["l"]
            levels = {"S2": p - width, "S1": 2 * p - fact["h"], "P": p, "R1": 2 * p - fact["l"], "R2": p + width}
            row |= levels | {"zone": ZONES[sum(f["last"] >= x for x in levels.values())], "line": [*fact["x"], f["last"]], "rsi": stock_facts.rsi(fact, f["last"]), "high_before": fact["h"], "low_before": fact["l"],
                             **{f"from{n}": (f["last"] / fact[f"a{n}"] - 1.0) * 100.0 if fact[f"a{n}"] else None for n in (50, 200)}}
            if fact["y"]:
                low, high = fact["y"]
                row["year"] = "new high" if f["high"] > high else "new low" if f["low"] < low else "near high" if (1.0 - f["last"] / high) * 100.0 <= NEAR_YEAR else ""
        out.append(row)
    return pd.DataFrame(out, columns=FIGURES), left_out


LABELS: dict[str, tuple[str, Callable[[pd.DataFrame], pd.Series]]] = {          # label: (what it means, which rows)
    "Opened at the low": ("The day's low is its first price, and the price now is higher.", lambda t: (t["open"] <= t["low"] * (1 + SAME)) & (t["price"] > t["open"])),
    "Opened at the high": ("The day's high is its first price, and the price now is lower.", lambda t: (t["open"] >= t["high"] * (1 - SAME)) & (t["price"] < t["open"])),
    "At the day's high": ("The price is in the top 2% of the day's range.", lambda t: t["place"] >= NEAR_END),
    "At the day's low": ("The price is in the bottom 2% of the day's range.", lambda t: t["place"] <= 100 - NEAR_END),
    "Above the first 15 minutes": ("The price is above everything traded from 9:15 to 9:30.", lambda t: t["price"] > t["first_high"]),
    "Below the first 15 minutes": ("The price is under everything traded from 9:15 to 9:30.", lambda t: t["price"] < t["first_low"]),
    "Above the day before": ("The price is above the high of the session before.", lambda t: t["price"] > t["high_before"]),
    "Below the day before": ("The price is under the low of the session before.", lambda t: t["price"] < t["low_before"]),
    "New one-year high": ("Today's high is above every price of the last year.", lambda t: t["year"] == "new high"),
    "New one-year low": ("Today's low is under every price of the last year.", lambda t: t["year"] == "new low"),
    "Much traded": (f"At least {MUCH} times as busy as usual for this time of day.", lambda t: t["busy"].round(1) >= MUCH),
    "Gap still open": ("The price jumped at the open and has not come back to the last close.", lambda t: t["filled"].eq(False)),
}


def labels(table: pd.DataFrame) -> dict[str, pd.Series]:
    """{label: which rows carry it}; a blank figure never carries one."""
    numbers = table.assign(**{c: pd.to_numeric(table[c]) for c in ("place", "high_before", "low_before", "busy", "first_high", "first_low")})
    return {name: rule(numbers).fillna(False).astype(bool) for name, (_, rule) in LABELS.items()}


ORDERS: dict[str, tuple[str, bool]] = {"Biggest rise": ("change", False), "Biggest fall": ("change", True), "Name": ("stock", True), "Busiest": ("busy", False), "Biggest gap up": ("gap", False), "Biggest gap down": ("gap", True), "Highest RSI": ("rsi", False), "Lowest RSI": ("rsi", True)}


def order(table: pd.DataFrame, by: str) -> pd.DataFrame:
    """The rows in the chosen order, blanks last."""
    column, rising = ORDERS[by]
    return table.sort_values([column, "stock"], ascending=[rising, True], na_position="last", kind="stable") if column != "stock" else table.sort_values("stock")


# ---- pictures

LOOK = f"""<style>
.bd{{color:{INK};font-variant-numeric:tabular-nums;font-size:.86rem;line-height:1.35}} .bd *{{box-sizing:border-box}} .bd small,.bd .s{{color:{SOFT};font-size:.76rem}}
.bd .u{{color:{UP}}} .bd .d{{color:{DOWN}}} .bd h3{{margin:0 0 .55rem;font-size:.95rem;font-weight:600;padding:0}} .bd p{{margin:.45rem 0 0}}
.bdg{{display:flex;flex-wrap:wrap;gap:.8rem;margin-bottom:.8rem}} .bdc{{background:{CARD};border:1px solid {LINE};border-radius:.8rem;padding:.9rem 1rem;min-width:0;flex:1 1 19rem}} .bdw{{flex-basis:100%}}
.bdb{{display:flex;gap:2px;height:.8rem;margin:.5rem 0}} .bdb i{{display:block;min-width:2px}} .bdb i:first-child{{border-radius:.4rem 0 0 .4rem}} .bdb i:last-child{{border-radius:0 .4rem .4rem 0}}
.bdr{{display:grid;grid-template-columns:minmax(0,1fr) 60px minmax(4.3rem,auto);gap:.6rem;align-items:center;padding:.26rem 0;border-top:1px solid {LINE}}} .bdr:first-of-type{{border-top:0}} .bdr>*{{text-align:right;white-space:nowrap}} .bdr>:first-child{{text-align:left;overflow:hidden;text-overflow:ellipsis}}
.bdh{{display:grid;grid-template-columns:minmax(0,11.5rem) minmax(0,1fr) 5.2rem;gap:.6rem;align-items:center;padding:.18rem 0;break-inside:avoid}} .bd2{{columns:26rem 2;column-gap:2.2rem}} .bdh>:last-child{{text-align:right;white-space:nowrap}}
.bdx{{position:relative;height:.72rem;background:linear-gradient({LINE},{LINE}) 50% 0/1px 100% no-repeat}} .bdx i{{position:absolute;top:0;bottom:0}} .bdx .r{{left:calc(50% + 1px);background:{UP};border-radius:0 4px 4px 0}} .bdx .l{{right:calc(50% + 1px);background:{DOWN};border-radius:4px 0 0 4px}}
.bdn{{display:grid;grid-template-columns:repeat(auto-fit,minmax(8.5rem,1fr));gap:.7rem 1rem;margin-top:.8rem}} .bdn b{{display:block;font-size:1.3rem;font-weight:600;line-height:1.2}}
.bdm{{position:relative;height:.5rem;border-radius:.25rem;background:linear-gradient(90deg,{DOWN},#4a5752 50%,{UP});margin:.45rem 0 .2rem}} .bdm i{{position:absolute;top:-.22rem;width:.3rem;height:.94rem;border-radius:.15rem;background:{INK};box-shadow:0 0 0 2px {CARD};transform:translateX(-50%)}}
.bdt{{overflow:auto;color-scheme:dark;max-height:72vh;border:1px solid {LINE};border-radius:.8rem;background:{CARD}}} .bdt table{{border-collapse:separate;border-spacing:0;width:100%;font-size:.84rem;margin:0;color:{INK}}} .bdt th,.bdt td{{padding:.42rem .65rem;text-align:right;white-space:nowrap;border:0;border-bottom:1px solid {LINE}}}
.bdt th{{position:sticky;top:0;z-index:2;background:#1B2623;color:{SOFT};font-weight:500;font-size:.75rem}} .bdt th:first-child,.bdt td:first-child{{position:sticky;left:0;z-index:1;text-align:left;background:{CARD};border-right:1px solid {LINE}}} .bdt th:first-child{{z-index:3;background:#1B2623}} .bdt td:first-child small{{display:block;max-width:9.5rem;overflow:hidden;text-overflow:ellipsis}} .bdt tr:hover td{{background:#1B2623}} .bdt .w{{text-align:left}}
.chg{{display:inline-block;min-width:4.4rem;padding:.12rem .45rem;border-radius:.4rem;font-weight:600;text-align:center}} .chg.u{{background:#17382B}} .chg.d{{background:#40211F}} .chg.o{{background:#26322E}}
.tag{{display:inline-block;padding:.08rem .45rem;border-radius:.6rem;border:1px solid {LINE};font-size:.72rem;margin-right:.25rem}} .hot{{background:#352B14;color:#F3CF86;border-color:#5a4720}}
.bdp{{position:relative;width:6rem;height:.4rem;border-radius:.2rem;background:{LINE};display:inline-block;vertical-align:middle}} .bdp i{{position:absolute;top:-.2rem;width:.25rem;height:.8rem;border-radius:.12rem;background:{MARK};transform:translateX(-50%)}}
</style>"""
NONE = "<span class='s'>–</span>"
words = lambda x: html.escape(str(x))          # noqa: E731


def _side(x: float) -> str:
    """The colour class of a figure."""
    return "u" if x > 0 else "d" if x < 0 else "o"


def _money(x: float) -> str:
    """A price: paise only where they matter."""
    return f"{x:,.{0 if x >= 10000 else 1 if x >= 1000 else 2}f}"


def _blank(x: Any) -> bool:
    """No figure."""
    return x is None or (isinstance(x, float) and x != x)


def _signed(x: Any, unit: str = "%", decimals: int = 1) -> str:
    """A signed figure in its colour, or a dash."""
    return NONE if _blank(x) else f"<span class='{_side(x)}'>{x:+.{decimals}f}{unit}</span>"


def _image(drawing: str, says: str, style: str) -> str:
    """A drawing as a picture."""
    return f"<img alt='{words(says)}' style='{style}' src='data:image/svg+xml;base64,{base64.b64encode(drawing.encode()).decode()}'>"


def spark(line: Sequence[float] | None, name: str = "", wide: int = 72, high: int = 22) -> str:
    """The last closes as a small line with a dot at today's price, green when it stands above the first."""
    if not isinstance(line, (list, tuple)) or len(line) < 3:
        return ""
    low, span = min(line), (max(line) - min(line)) or 1.0
    at = [(2 + i * (wide - 6) / (len(line) - 1), high - 3 - (v - low) / span * (high - 6)) for i, v in enumerate(line)]
    colour = UP if line[-1] >= line[0] else DOWN
    return _image(f"<svg xmlns='http://www.w3.org/2000/svg' width='{wide}' height='{high}' viewBox='0 0 {wide} {high}'><polyline fill='none' stroke='{colour}' stroke-width='1.5' stroke-linejoin='round' "
            f"points='{' '.join(f'{x:.1f},{y:.1f}' for x, y in at)}'/><circle cx='{at[-1][0]:.1f}' cy='{at[-1][1]:.1f}' r='2.2' fill='{colour}'/></svg>", f"{name} last {len(line)} days: {(line[-1] / line[0] - 1) * 100:+.1f}%", f"width:{wide}px;height:{high}px;display:inline-block;vertical-align:middle")


def _change(x: float) -> str:
    """The change as a coloured box with an arrow."""
    return f"<span class='chg {_side(x)}'>{'▲' if x > 0 else '▼' if x < 0 else '■'} {abs(x):.2f}%</span>"


def _place(x: Any) -> str:
    """Where the price stands between the day's low and high."""
    return "" if _blank(x) else f"<span class='bdp' role='img' aria-label='{x:.0f} of 100 between the low and the high'><i style='left:{x:.0f}%'></i></span>"


def _page(head: Sequence[str], body: Sequence[Sequence[str]], left: Sequence[int] = ()) -> str:
    """A table with a fixed head and first column. A column without a single figure is left out."""
    full = [i for i in range(len(head)) if any(r[i] not in ("", NONE) for r in body)]
    head, body, left = [head[i] for i in full], [[r[i] for i in full] for r in body], [n for n, i in enumerate(full) if i in left]
    side = lambda i: " class='w'" if i in left else ""          # noqa: E731
    return LOOK + "<div class='bd bdt'><table><thead><tr>" + "".join(f"<th{side(i)}>{words(h)}</th>" for i, h in enumerate(head)) + "</tr></thead><tbody>" + "".join("<tr>" + "".join(f"<td{side(i)}>{c}</td>" for i, c in enumerate(r)) + "</tr>" for r in body) + "</tbody></table></div>"


def prices(table: pd.DataFrame) -> str:
    """View one: price, the day's range, gap, trading, RSI, last days."""
    body = []
    for r in table.to_dict("records"):
        filled = "" if r["filled"] is None else "<span class='tag'>filled</span>" if r["filled"] else "<span class='tag hot'>open</span>"
        busy = NONE if _blank(r["busy"]) else f"<span class='tag hot'>{r['busy']:.1f}×</span>" if round(r["busy"], 1) >= MUCH else f"{r['busy']:.1f}×"
        body.append([f"<b>{words(r['stock'])}</b><small>{words(r['sector'])}</small>", _change(r["change"]), f"<b>{_money(r['price'])}</b>", spark(r["line"], r["stock"]), f"<span class='s'>{_money(r['low'])}</span> {_place(r['place'])} <span class='s'>{_money(r['high'])}</span>",
                     _money(r["open"]), _signed(r["gap"], decimals=2), filled, _signed(r["from1015"], decimals=2), _signed(r["from1445"], decimals=2), busy, *(NONE if _blank(r[k]) else f"{r[k]:.0f}" for k in ("rsi15", "rsi60", "rsi")), f"<span class='tag hot'>{words(r['year'])}</span>" if r["year"] in ("new high", "new low") else words(r["year"] or "")])
    return _page(["Stock", "Change", "Price", "Last days", "Low, now, high", "Open", "Gap", "Gap filled?", "Since 10:15", "Since 14:45", "Traded", "RSI 15 min", "RSI 1 hour", "RSI day", "One year"], body, (14,))


def levels(table: pd.DataFrame) -> str:
    """View two: the pivots made from the session before, the averages, and the labels."""
    marked, body = labels(table), []
    for i, r in table.iterrows():
        cell = lambda x: NONE if _blank(x) else _money(x)          # noqa: E731
        body.append([f"<b>{words(r['stock'])}</b><small>{words(r['sector'])}</small>", _change(r["change"]), f"<b>{_money(r['price'])}</b>", f"<span class='tag'>{words(r['zone'])}</span>" if r["zone"] else "", *(cell(r[k]) for k in ("S2", "S1", "P", "R1", "R2")),
                     _signed(r["from50"]), _signed(r["from200"]), "".join(f"<span class='tag'>{words(name)}</span>" for name, on in marked.items() if on[i])])
    return _page(["Stock", "Change", "Price", "Stands", "S2", "S1", "Pivot", "R1", "R2", "From 50-day average", "From 200-day average", "Labels"], body, (3, 11))


def _bars(figures: Sequence[tuple[str, float, str]], unit: Callable[[float], str]) -> str:
    """Bars from the middle: right and green up, left and red down; (name, figure, a small note under the name)."""
    sizes = sorted(abs(v) for _, v, _ in figures)
    full = (sizes[int(0.95 * (len(sizes) - 1))] or sizes[-1] or 1.0) if sizes else 1.0
    return "".join(f"<div class='bdh'><span>{words(name)}<br><small>{words(note)}</small></span><span class='bdx'><i class='{'r' if v > 0 else 'l'}' style='width:{min(abs(v) / full, 1.0) * 49:.1f}%'></i></span><span class='{_side(v)}'>{unit(v)}</span></div>" for name, v, note in figures)


def card(title: str, inside: str, wide: bool = False) -> str:
    """One box of the front page."""
    return f"<div class='bdc{' bdw' if wide else ''}'><h3>{words(title)}</h3>{inside}</div>"


def cards(*lines: Sequence[str]) -> str:
    """Each line of boxes side by side, one below the other on a phone."""
    return LOOK + "".join("<div class='bd bdg'>" + "".join(parts) + "</div>" for line in lines if (parts := [p for p in line if p]))


def breadth(table: pd.DataFrame) -> str:
    """How many rise and fall, how many stand above their long average, new highs and lows."""
    up, down, total = int((table["change"] > 0).sum()), int((table["change"] < 0).sum()), len(table)
    flat, long = total - up - down, pd.to_numeric(table["from200"]).dropna()
    parts = "".join(f"<i style='flex:{n} 0 0;background:{c}'></i>" for n, c in ((up, UP), (flat, "#5A6661"), (down, DOWN)) if n)
    known, year = int(table["year"].notna().sum()), table["year"].value_counts()
    facts = [(f"{(long > 0).mean() * 100:.0f}%", "stand above their 200-day average")] if len(long) else []
    facts += [(str(int(year.get("new high", 0))), "made a new one-year high"), (str(int(year.get("new low", 0))), "made a new one-year low"), (f"{int(year.get('near high', 0))}", f"are within {NEAR_YEAR:.0f}% of their one-year high")] if known else []
    return card(f"{total} large and middle stocks", f"<span class='u'>▲ {up} rise</span> &nbsp; {flat} flat &nbsp; <span class='d'>▼ {down} fall</span><div class='bdb'>{parts}</div>The middle stock: {_signed(float(table['change'].median()), decimals=2)}"
                + ("<div class='bdn'>" + "".join(f"<div><b>{a}</b><small>{words(b)}</small></div>" for a, b in facts) + "</div>" if facts else ""), wide=True)


def movers(table: pd.DataFrame, rising: bool, most: int = 6) -> str:
    """The biggest rises or falls, each with its last days."""
    part = order(table[table["change"] > 0] if rising else table[table["change"] < 0], "Biggest rise" if rising else "Biggest fall").head(most)
    lines = "".join(f"<div class='bdr'><span><b>{words(r['stock'])}</b><br><small>{words(r['sector'])}</small></span>{spark(r['line'], r['stock'], 60) or '<span></span>'}<span><span class='{_side(r['change'])}'>{'▲' if rising else '▼'} {abs(r['change']):.2f}%</span><br><small>{_money(r['price'])}</small></span></div>" for r in part.to_dict("records"))
    return card("Biggest rises" if rising else "Biggest falls", lines or "<small>None.</small>")


def sectors(table: pd.DataFrame) -> str:
    """The middle stock of every sector, the best first."""
    found = [(str(name), float(g["change"].median()), f"{int((g['change'] > 0).sum())} up, {int((g['change'] < 0).sum())} down") for name, g in table.groupby("sector") if len(g) >= MIN_SECTOR and name != OTHER]
    return card("Sectors: the middle stock of each", "<div class='bd2'>" + _bars(sorted(found, key=lambda f: -f[1]), lambda v: f"{v:+.2f}%") + "</div>", wide=True) if found else ""


def flows(cash: pd.DataFrame, most: int = 16) -> str:
    """What foreign and Indian funds bought more than they sold, in crore, by day."""
    if cash.empty:
        return ""
    out = ""
    for who, name in (("FII", "Foreign funds (FII)"), ("DII", "Indian funds (DII)")):
        days = cash[who].dropna().tail(most)
        if days.empty:
            continue
        full, wide = max(days.abs().max(), 1.0), 100.0 / most
        bars = "".join(f"<rect x='{(most - len(days) + i) * wide + .6:.1f}' width='{wide - 1.2:.1f}' y='{20 - max(v, 0) / full * 18:.1f}' height='{max(abs(v) / full * 18, .4):.1f}' fill='{UP if v > 0 else DOWN}'/>" for i, v in enumerate(days))
        last = float(days.iloc[-1])
        out += (f"<div style='margin-top:.35rem'>{name}: <b class='{_side(last)}'>{'bought' if last > 0 else 'sold'} ₹{abs(last):,.0f} crore</b> <small>net on {days.index[-1]:%d %b}</small>"
                + _image(f"<svg xmlns='http://www.w3.org/2000/svg' width='100' height='40' viewBox='0 0 100 40' preserveAspectRatio='none'>{bars}<line x1='0' x2='100' y1='20' y2='20' stroke='{SOFT}' stroke-width='.3'/></svg>", f"{name}, in crore: " + ", ".join(f"{d:%d %b} {v:+,.0f}" for d, v in days.items()), "width:100%;height:44px;display:block")
                + f"<small>{len(days)} stored days together: {days.sum():+,.0f} crore</small></div>")
    return card("What the big funds did", out) if out else ""


def world(series: Mapping[str, Sequence[tuple[dt.date, float]]]) -> str:
    """Prices from outside India: the newest stored value of each and its last days."""
    lines = ""
    for name, points in series.items():
        if len(points) < 2:
            continue
        (_, before), (day, now) = points[-2:]
        rate = "%" in name          # a yield moves in points
        lines += f"<div class='bdr'><span>{words(name)}<br><small>on {day:%d %b}</small></span>{spark([v for _, v in points[-15:]], name, 60) or '<span></span>'}<span>{now:,.2f}<br>{_signed(now - before if rate else (now / before - 1) * 100, ' pt' if rate else '%', 2)}</span></div>"
    return card("Outside India", lines + "<p><small>Last stored closes, some days old: the source publishes late.</small></p>") if lines else ""


def mood(table: pd.DataFrame, vix: Sequence[float]) -> str:
    """Four plain measures from 0 (fearful) to 100 (confident), each with its own words. Not added up into one figure: no test says how much each should count."""
    long, ends = pd.to_numeric(table["from200"]).dropna(), table["year"].value_counts()
    high, low = int(ends.get("new high", 0)), int(ends.get("new low", 0))
    parts = [("Rising stocks today", (table["change"] > 0).mean() * 100, f"{(table['change'] > 0).mean() * 100:.0f} in 100 rise")]
    if len(long):
        parts.append(("Long trend", (long > 0).mean() * 100, f"{(long > 0).mean() * 100:.0f} in 100 stand above their 200-day average"))
    if high + low:
        parts.append(("New highs against new lows", high / (high + low) * 100, f"{high} new one-year highs, {low} new lows"))
    if len(vix) >= 60:
        calmer = sum(v > vix[-1] for v in vix[:-1]) / (len(vix) - 1) * 100
        parts.append(("Calm (India VIX)", calmer, f"VIX {vix[-1]:.1f} at the last close: {calmer:.0f} in 100 of the last {len(vix) - 1} days were more nervous"))
    return card("Mood of the market", "".join(f"<div style='margin-top:.55rem'>{words(name)}<div class='bdm' role='img' aria-label='{x:.0f} of 100'><i style='left:{min(max(x, 1), 99):.0f}%'></i></div><small>{words(note)}</small></div>" for name, x, note in parts) + "<p><small>Left: fearful. Right: confident. It describes today and does not say what comes next.</small></p>")


def by_minute(table: pd.DataFrame) -> bool:
    """Whether the money was counted minute by minute for enough stocks."""
    return len(table) > 0 and pd.to_numeric(table["money"]).notna().mean() >= WHOLE


def shares(table: pd.DataFrame) -> pd.DataFrame:
    """The stocks with `net`: crore bought less sold, estimated. Counted by the minute (`day_minutes.flow`); without that it is what was traded times where the price stands, -1 at the low to +1 at the high. Never a mix of both."""
    part = table.assign(net=pd.to_numeric(table["money"]) if by_minute(table) else table["crore"] * (pd.to_numeric(table["place"]) / 50.0 - 1.0))
    return part[part["net"].notna()]


def money(table: pd.DataFrame) -> pd.DataFrame:
    """sector, net (crore, estimated), traded (crore), into and out of (the three stocks with the most each way); the biggest inflow first."""
    out = []
    for name, g in shares(table).groupby("sector"):
        ranked = g.sort_values(["net", "stock"], ascending=[False, True])
        out.append({"sector": name, "net": float(g["net"].sum()), "traded": float(g["crore"].sum()), "into": list(ranked[ranked["net"] > 0]["stock"].head(3)), "out": list(ranked[ranked["net"] < 0]["stock"].tail(3))[::-1]})
    return pd.DataFrame(out, columns=["sector", "net", "traded", "into", "out"]).sort_values("net", ascending=False).reset_index(drop=True)


def money_picture(found: pd.DataFrame) -> str:
    """The whole market in a line, every sector as a bar, and the stocks behind the strongest on both sides."""
    total, traded = float(found["net"].sum()), float(found["traded"].sum())
    into, out = float(found.loc[found["net"] > 0, "net"].sum()), float(-found.loc[found["net"] < 0, "net"].sum())
    crore = lambda v: f"{v:+,.0f} cr"          # noqa: E731
    top = card("The whole board", f"<b class='{_side(total)}' style='font-size:1.3rem'>{'More buying' if total > 0 else 'More selling'}: {crore(total)}</b> <small>of ₹{traded:,.0f} crore traded</small>"
               f"<div class='bdb'><i style='flex:{into:.1f} 0 0;background:{UP}'></i><i style='flex:{out:.1f} 0 0;background:{DOWN}'></i></div><span class='u'>▲ into sectors ₹{into:,.0f} crore</span> &nbsp; <span class='d'>▼ out of sectors ₹{out:,.0f} crore</span>", wide=True)
    bars = card("Every sector", _bars([(r.sector, r.net, f"₹{r.traded:,.0f} crore traded") for r in found.itertuples()], crore), wide=True)

    def behind(title: str, rows: pd.DataFrame, side: str, colour: str) -> str:
        """The sectors of one side with their leading stocks."""
        lines = "".join(f"<div style='padding:.35rem 0;border-top:1px solid {LINE}'><b>{words(r['sector'])}</b> <span class='{colour}'>{crore(r['net'])}</span><br>{''.join(f'<span class=tag>{words(s)}</span>' for s in r[side]) or '<small>no stock on this side</small>'}</div>" for r in rows.to_dict("records"))
        return card(title, lines or "<small>None.</small>")
    return cards([top, bars], [behind("Most money in, and the stocks behind it", found[found["net"] > 0].head(5), "into", "u"), behind("Most money out, and the stocks behind it", found[found["net"] < 0].tail(5).iloc[::-1], "out", "d")])
