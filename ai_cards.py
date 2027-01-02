"""The cards of the helper (`ai_helper.py`): each answers one question about the app's own data, worked out here and shown on this server's page only. Nothing of a card goes to Google.

Failure model (written before the code):
- One part cannot be read: that card says so by its kind of failure, the others stand.
- An old figure passes for a new one: every card names the day or minute of its figures.
- The size of a trade without a stop: no stop is made up; the lower end of the usual week stands there as an example, called one.
- A list, a guess or a range is taken for advice: each card says whether its content has passed a test.
- The live scan needs Upstox: beyond the share of `scan_guard` no price is read then.
Reads only, no orders."""
from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

import ai_helper as helper
import ai_view
import company_search as finder
import proven
import risk_view as rv
import touch_chance as touch
import trade_cost as costs

LOGGER = logging.getLogger("ai_cards")
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
SLIP = 0.05          # % a side, as the calculator starts
KIND_OF = dict(zip(helper.KINDS, costs.KINDS, strict=True))
LOTS = ("futures", "option")
UNPROVEN = "Unproven: no list or signal here has passed its test."


@dataclass
class Card:
    """What is drawn: a title, lines (`text`: shown without formatting, for words of others), a table, a door to a page."""
    title: str
    lines: list[str] = field(default_factory=list)
    table: pd.DataFrame | None = None
    text: list[str] = field(default_factory=list)
    go: tuple[str, str, dict[str, Any]] | None = None


def _not_here() -> Any:
    """Stands for a source this desk does not have."""
    raise ValueError("Not to be read here")


@dataclass
class Desk:
    """What the cards read from. `price(symbol)` gives an Upstox quote or raises; `notes()` the owner's notes; `money` his capital and limits."""
    repo: Any
    names: Mapping[str, Mapping[str, str]]
    now: dt.datetime
    money: Mapping[str, Any]
    price: Callable[[str], Mapping[str, Any]]
    notes: Callable[[], Mapping[str, list[Mapping[str, Any]]]]
    market: Callable[[], Mapping[str, Any]] = _not_here          # `market_home.StripCache.get`
    companies: Callable[[], pd.DataFrame] = _not_here          # `company_search.load`

    def key(self, stock: str) -> str:
        """Upstox's name of the share."""
        return "NSE_EQ|" + self.names[stock]["isin"]


def _rows(desk: Desk, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
    """One question to the database, READ ONLY."""
    import fo_positioning as fop
    return fop._read(desk.repo, {"rows": (sql, params)})["rows"]


def _company(stock: str) -> tuple[str, str, dict[str, Any]]:
    """The door to the company's own page."""
    return "Open the company page", "pages/Fundamentals.py", {"company_stock": stock, "fundamentals_tab": "One company"}


def _last(desk: Desk, stock: str) -> tuple[float, dt.datetime]:
    """(last price, when it was traded)."""
    quote = desk.price(stock)
    return float(quote["last_price"]), dt.datetime.fromtimestamp(int(quote["last_trade_time"]) / 1000, IST)


def _price(desk: Desk, stock: str, _: Mapping[str, Any]) -> Card:
    """The price now, or the last one with its day."""
    quote = desk.price(stock)
    last, at = float(quote["last_price"]), dt.datetime.fromtimestamp(int(quote["last_trade_time"]) / 1000, IST)
    before, ohlc = last - float(quote.get("net_change") or 0), quote.get("ohlc") or {}
    when = f"{at:%H:%M} today" if at.date() == desk.now.date() else f"{at:%a %d %b, %H:%M}"
    lines = [f"**₹{last:,.2f}**" + (f" ({(last / before - 1) * 100:+.2f}% from the close before)" if before > 0 else "") + f", last trade {when}."]
    if ohlc.get("low") and ohlc.get("high"):
        lines.append(f"That day between ₹{float(ohlc['low']):,.2f} and ₹{float(ohlc['high']):,.2f}.")
    return Card(f"{stock}: price", lines, go=("Open the chart", "pages/Technical_Analysis.py", {"chart_stock": stock}))


def _found_range(desk: Desk, stock: str) -> dict[str, Any] | None:
    """The newest stored ranges of the stock."""
    import stock_ranges
    desk.repo.ensure_schema()
    with desk.repo.connect() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        return stock_ranges.one(conn, stock)


def _range(desk: Desk, stock: str, _: Mapping[str, Any]) -> Card:
    """How far it usually moves: the one forecast that passed."""
    import stock_ranges
    found = _found_range(desk, stock)
    if found is None:
        return Card(f"{stock}: how far it moves", ["No range is stored for this stock (it is worked out for NIFTY 500 stocks with a long enough history)."])
    table = pd.DataFrame([{"after": stock_ranges.WHEN[h], "usually ends from": round(low, 2), "to": round(high, 2)} for h, (low, high) in found["ends"].items()])
    return Card(f"{stock}: how far it moves", [f"From the close of {found['day']:%d %b}, ₹{found['price']:,.2f}. Right 8 times in 10 in its test. It does not say up or down."], table, go=_company(stock))


def _touch(desk: Desk, stock: str, asked: Mapping[str, Any]) -> Card:
    """How many of 100 such cases touched the asked price on the way."""
    found = _found_range(desk, stock)
    if found is None:
        return Card(f"{stock}: how often is it touched", ["No range is stored for this stock, so nothing can be said (it is worked out for NIFTY 500 stocks with a long enough history)."])
    begin = found["price"]
    if "level" in asked:
        targets = [asked["level"]]
        if not 0.5 < targets[0] / begin < 2:
            raise ValueError(f"₹{targets[0]:,.2f} is too far from its last close of ₹{begin:,.2f}: type a price nearer to it")
    else:
        targets = [begin * (1 + sign * asked["percent"] / 100) for sign in ((-1, 1) if asked.get("both") else (1,))]
    table = pd.DataFrame([{"price": round(p, 2), "that is": f"{(p / begin - 1) * 100:+.1f}%", "touched within one week": touch.in_words(touch.chance(found, touch.WEEK, begin, p) or 0.0)} for p in targets])
    return Card(f"{stock}: how often is it touched", [f"Counted from the close of {found['day']:%d %b}, ₹{begin:,.2f}: in how many of 100 such cases the price touched it within five sessions. This passed its test.", "How often, not which way: nobody here knows that."], table, go=_company(stock))


def _facts(desk: Desk, stock: str, entry: float | None) -> tuple[list[str], list[str]]:
    """(reasons to look twice, what could not be checked)."""
    import safety_filter as safety
    day, key = desk.now.date(), desk.key(stock)
    return safety.reasons({"symbol": stock, "key": key, "entry": entry}, safety.read_facts(desk.repo, [stock], [key], day, only=stock), day)


def _careful(desk: Desk, stock: str, _: Mapping[str, Any]) -> Card:
    """Ban, watch lists, thin trading, dates."""
    said, missing = _facts(desk, stock, None)
    lines = [] if said else ["Nothing on the exchange's lists speaks against it today. That is no reason to buy it."]
    if missing:
        lines.append("Not checked: " + ", ".join(missing) + ".")
    return Card(f"{stock}: look twice", lines, text=said, go=_company(stock))


def _plan(desk: Desk, stock: str | None, asked: Mapping[str, Any]) -> tuple[dict[str, Any], float, float, float, str, list[str]]:
    """(the sized trade, entry, stop, target multiple, kind, how missing figures were filled). ValueError in plain words when a figure is missing that nobody may make up."""
    said = []
    entry, stop = asked.get("entry"), asked.get("stop")
    if asked.get("kind") == "option" and None in (entry, stop):          # the stock's own price and range say nothing about a premium
        raise ValueError("For an option type its premium as the entry and a stop for the premium")
    if entry is None:
        if stock is None:
            raise ValueError("Name the stock or type an entry price")
        entry, at = _last(desk, stock)
        said.append(f"Entry: the last price, ₹{entry:,.2f} ({at:%d %b %H:%M}).")
    if stop is None:
        found = _found_range(desk, stock) if stock else None
        if found is None or 5 not in found["ends"]:
            raise ValueError("Type a stop price: without one nobody can say how many shares")
        stop = round(found["ends"][5][0] / found["price"] * entry, 2)
        said.append(f"You typed no stop. ₹{stop:,.2f} is only an example: the lower end of the stock's usual week.")
    if stop == entry:
        raise ValueError("The stop is the entry price: there must be a distance between them")
    way = "long" if stop < entry else "short"
    kind = KIND_OF.get(asked.get("kind") or "", "Delivery (kept overnight or longer)" if way == "long" else "Same day (intraday)")
    if kind not in costs.kinds(way):
        raise ValueError("A stop above the entry means selling first: that works for the same day or with futures")
    if asked.get("kind") in LOTS:
        said.append("Counted in single units. Futures and options trade in whole lots only: open the calculator and type the lot size of the contract.")
    capital = float(desk.money["sb_investment_capital"]) or 1.0
    risk = asked.get("risk") or capital * float(desk.money["sb_max_risk_pct"]) / 100
    if "risk" not in asked:
        said.append(f"Money at risk: ₹{risk:,.0f}, {float(desk.money['sb_max_risk_pct']):g}% of ₹{capital:,.0f} from your settings.")
    if risk > capital:
        raise ValueError(f"₹{risk:,.0f} at risk is more than your capital of ₹{capital:,.0f} in Settings")
    target = asked.get("target")
    if target is not None and (target > entry) != (way == "long"):
        raise ValueError("The target is on the same side as the stop")
    times = abs(target - entry) / abs(entry - stop) if target is not None else 2.0
    size = lambda cost: rv.size_trade(capital, risk / capital * 100, float(desk.money["sb_max_position_pct"]), entry, stop, times, way, cost)
    found, _ = costs.sized(size, kind, way, entry, stop, 1, SLIP)
    return dict(found) | {"way": way, "capital": capital}, entry, stop, times, kind, said


def _size(desk: Desk, stock: str | None, asked: Mapping[str, Any]) -> Card:
    """How many shares."""
    trade, entry, stop, _, kind, said = _plan(desk, stock, asked)
    name = f"{stock}: " if stock else ""
    door = ("Open the calculator", "pages/Risk_Management.py", {"size_mode": "Type it", "size_entry": float(entry), "size_stop": float(stop), "size_dir": trade["way"]})
    if not trade["qty"]:
        return Card(f"{name}how many shares", [*said, "None: the costs and the distance to the stop are larger than the money at risk."], go=door)
    lost = trade["rupees_at_risk"]
    return Card(f"{name}how many {'units' if asked.get('kind') in LOTS else 'shares'}", [f"**{trade['qty']:,} {'units' if asked.get('kind') in LOTS else 'shares'}**, ₹{trade['position_value']:,.0f} in all. At the stop of ₹{stop:,.2f} about ₹{lost:,.0f} is lost, all costs included.", f"Limited by the {trade['binding']}. Counted as: {kind.lower()}.", *said], go=door)


def _check(desk: Desk, stock: str | None, asked: Mapping[str, Any]) -> Card:
    """A planned trade against the stock's usual moves, its costs and the exchange's lists."""
    trade, entry, stop, times, kind, said = _plan(desk, stock, asked)
    lines, table, text = list(said), None, []
    if asked.get("target") is None:
        lines.append(f"You typed no target. ₹{trade['target']:,.2f} is twice the distance of the stop, as an example.")
    if trade["qty"]:
        ends = lambda leave: (entry, leave) if trade["way"] == "long" else (leave, entry)
        won = abs(trade["target"] - entry) * trade["qty"] - costs.round_trip(kind, *ends(trade["target"]), trade["qty"], SLIP)["all"]
        lines.append(f"**{trade['qty']:,} {'units' if asked.get('kind') in LOTS else 'shares'}.** Reward to risk {times:.2f} before costs, {won / trade['rupees_at_risk']:.2f} after them." + (" The costs are larger than the gain at the target." if won <= 0 else f" It must win about {100 * trade['rupees_at_risk'] / (trade['rupees_at_risk'] + won):.0f} times in 100 to come out even."))
    else:
        lines.append("No share fits: the costs and the distance to the stop are larger than the money at risk.")
    if stock and (found := _found_range(desk, stock)):
        table = rv.beside_range(found, entry, stop, trade["target"]).round(2)
        if touched := touch.said(found, entry, stop, trade["target"]):
            lines.append(touched)
        lines.append("A stop marked 'inside' can be reached by an ordinary move. A target marked 'outside' needs an unusual one.")
    if stock:
        text, missing = _facts(desk, stock, entry)
        if missing:
            lines.append("Not checked: " + ", ".join(missing) + ".")
    lines.append("This checks the arithmetic and the warnings. It does not say whether the trade will win.")
    return Card(f"{stock + ': ' if stock else ''}your plan", lines, table, text, ("Open the calculator", "pages/Risk_Management.py", {"size_mode": "Type it", "size_entry": float(entry), "size_stop": float(stop), "size_dir": trade["way"]}))


def _lists(desk: Desk, stock: str, _: Mapping[str, Any]) -> Card:
    """On which lists it stands and why. A list that cannot be read is named."""
    import market_home as mh
    import month_lists
    import not_today
    import ranked_lists as ranked
    lines, unread = [], []
    for name, read in (("daily lists", lambda: ranked.read_page(desk.repo)), ("monthly lists", lambda: month_lists.read_page(desk.repo))):
        titles = {**ranked.TITLES, **month_lists.TITLES}
        try:
            for lane, newest in read().items():
                for m in newest["members"]:
                    if m["symbol"] == stock:
                        title, rule = titles[lane]
                        lines.append(f"**{title}**, place {m['rank']}, list of {newest['list_date']:%d %b}. The rule: {rule}")
        except Exception as exc:
            LOGGER.warning("%s not read (%s)", name, type(exc).__name__)
            unread.append(name)
    try:
        rows, _, day = mh.read_candidates(desk.repo)
        if row := next((r for r in rows if r["symbol"] == stock), None):
            lines.append(f"**The scanner's stocks** of {day}: it passed the filters for trend, volume and price, with a stop {row['risk_pct']:.1f}% below the entry.")
        found = not_today.newest(desk.repo)
        if found and stock in not_today.shown(found, desk.now)[1]:
            lines.append("**Large stocks that may be weak** in the next session.")
    except Exception as exc:
        LOGGER.warning("scanner or weak list not read (%s)", type(exc).__name__)
        unread.append("the scanner's stocks")
    if unread:
        lines.append("Could not be read just now: " + ", ".join(unread) + ".")
    elif not lines:
        lines = ["It stands on none of the newest lists. The Momentum list has its own page."]
    return Card(f"{stock}: on which lists", [*lines, UNPROVEN], go=("Open all lists", "pages/Market_Home.py", {}))


def _news(desk: Desk, stock: str, _: Mapping[str, Any]) -> Card:
    """What it filed."""
    import exchange_view as xv
    table = xv.news_table(xv.read_stock_news(desk.repo, stock, desk.now.date()))
    if table.empty:
        return Card(f"{stock}: company news", [f"Nothing of the kinds that matter in the last {xv.STOCK_NEWS_BACK} days (rating, auditor, top managers, orders, courts, missed payments)."], go=_company(stock))
    return Card(f"{stock}: company news", ["As filed with the exchange, not a score."], table.drop(columns="stock").head(8), go=_company(stock))


def _owners(desk: Desk, stock: str, _: Mapping[str, Any]) -> Card:
    """What the promoters traded."""
    import exchange_view as xv
    table = xv.owner_table(xv.read_owner_trades(desk.repo, stock, desk.now.date()))
    return Card(f"{stock}: the promoters' own trades", [xv.owner_words(table, None), "A fact, not a signal: see 'What is proven'."], table.head(8) if len(table) else None, go=_company(stock))


def _ai(desk: Desk, stock: str, _: Mapping[str, Any]) -> Card:
    """What the news reader said, from its newest five mornings."""
    title, door = f"{stock}: what the news reader says", ("Open the AI's page", "pages/AI_Reader.py", {})
    if (found := ai_view.said(_rows(desk, ai_view.SAID_SQL, (ai_view.LANE, ai_view.VERSION)), stock)) is None:
        return Card(title, ["Nothing: in the last five stored mornings it filed nothing that the AI read."], go=door)
    return Card(title, [found[0] + (" In its words:" if found[1] else ""), "Unproven: the count of this AI ends by June 2027."], text=[found[1]] if found[1] else [], go=door)


def _note(desk: Desk, stock: str, _: Mapping[str, Any]) -> Card:
    """The owner's own words. Shown here only."""
    door = ("Open my notes", "pages/Fundamentals.py", {"note_company": stock, "fundamentals_tab": "My stocks and reasons"})
    notes = desk.notes().get(stock, [])
    if not notes:
        return Card(f"{stock}: my note", ["You have written no note on this stock."], go=door)
    n = notes[0]
    return Card(f"{stock}: my note", [f"Written {n['saved_at']:%d %b %Y}. Look again on {n['look_again']:%d %b %Y}. This note is shown here only; Google does not get it."], text=[f"Why: {n['reason']}", f"Must stay true: {n['must_hold']}"], go=door)


def _today(desk: Desk, _stock: str | None, _: Mapping[str, Any]) -> Card:
    """What matters today, each part on its own."""
    import safety_filter as safety
    day, lines, text = desk.now.date(), [], []
    lines += [note for note in (safety.expiry_note(day), safety.index_note(day)) if note]
    try:
        due = sorted(s for s, n in desk.notes().items() if n and n[0]["look_again"] <= day)
        lines.append("Your notes to look at again: " + (", ".join(due) or "none") + ".")
    except Exception as exc:
        LOGGER.warning("notes not read (%s)", type(exc).__name__)
        lines.append("Your notes could not be read just now.")
    try:
        rows = _rows(desk, ai_view.SAID_SQL, (ai_view.LANE, ai_view.VERSION))
        if rows and (day - rows[0]["list_date"]).days <= 4:
            strong = sorted((m for m in rows[0]["members"] if m.get("call") in ("up", "down") and m.get("strength", 0) >= 3), key=lambda m: (-m["strength"], m["symbol"]))
            lines.append(f"The news reader (an AI, unproven) read the filings since {rows[0]['list_date']:%d %b}: " + (f"{len(strong)} with a clear view." if strong else "no clear view."))
            text += [f"{m['symbol']}: {'better' if m['call'] == 'up' else 'worse'}. {m.get('why') or ''}" for m in strong[:8]]
        else:
            lines.append("The news reader has nothing new: it reads before 9:00 on trading days.")
    except Exception as exc:
        LOGGER.warning("the news reader's guesses not read (%s)", type(exc).__name__)
        lines.append("The news reader's guesses could not be read just now.")
    return Card("Today", lines, text=text, go=("Open Market today", "pages/Market_Home.py", {}))


def _weak(desk: Desk, _stock: str | None, _: Mapping[str, Any]) -> Card:
    """The ten names, as on the start page."""
    import not_today
    line, names = not_today.shown(not_today.newest(desk.repo), desk.now)
    return Card("Large stocks that may be weak", [line, *([", ".join(names)] if names else []), not_today.ABOUT])


def _proven(_desk: Desk, _stock: str | None, _: Mapping[str, Any]) -> Card:
    """What was tested."""
    return Card("What is proven", [proven.ANSWER], pd.DataFrame(proven.TESTED, columns=["idea", "tested on", "did it work?"]))


def _counting(_desk: Desk, _stock: str | None, _: Mapping[str, Any]) -> Card:
    """What is still open."""
    return Card("Still being counted", ["No result is worked out before its day."], pd.DataFrame(proven.COUNTING, columns=["idea", "when it is judged", "what it can find"]))


def _market(desk: Desk, _stock: str | None, _: Mapping[str, Any]) -> Card:
    """The indices, and the size of NIFTY's move against what option prices expect of one day."""
    found = desk.market()
    if "error" in found:
        raise ValueError(f"The indices could not be read ({found['error']})")
    quotes = {name: q for name, q in found["quotes"].items() if "unavailable" not in q}
    if not quotes:
        raise ValueError("The indices could not be read just now")
    at = dt.datetime.fromtimestamp(found["read_at"], IST)
    lines = [f"Read at {at:%H:%M} on {at:%a %d %b}. Outside market hours these are the last traded prices."]
    vix, nifty = quotes.get("India VIX", {}).get("last"), quotes.get("NIFTY 50", {}).get("change_pct")
    if vix:
        usual = vix / 252 ** 0.5
        lines.append(f"India VIX {vix:.2f}: option prices expect NIFTY to end a day within about {usual:.1f}% of where it began, two days in three." + ("" if nifty is None else f" The last move of {nifty:+.2f}% is {'larger' if abs(nifty) > usual else 'smaller'} than that."))
    lines.append("This says how much, not which way: nobody here knows that.")
    table = pd.DataFrame([{"index": name, "last": round(q["last"], 2), "change %": None if q["change_pct"] is None else round(q["change_pct"], 2)} for name, q in quotes.items()])
    return Card("The market", lines, table, go=("Open Market today", "pages/Market_Home.py", {}))


def _screen(desk: Desk, _stock: str | None, asked: Mapping[str, Any]) -> Card:
    """The companies that meet his conditions."""
    companies = desk.companies()
    if any(c["figure"] in finder.PRICED and companies[c["figure"]].isna().all() for c in asked["conditions"]):
        raise ValueError("P/E, P/B and the dividend yield need the last prices, and those could not be read just now: ask again in five minutes")
    found, pool, lacking = finder.search(companies, desk.names, asked["conditions"], asked["industry"])
    lines = ["\n".join(f"- {finder.words(c)}" for c in asked["conditions"])]
    where = f"{asked['industry']} companies" if asked["industry"] else "companies"
    lines.append(f"**{len(found)}** of {pool} {where} on file meet this." + (f" {lacking} are left out because one of the figures is not known for them" + (" (banks and lenders file no debt or margin of this kind)." if asked["industry"] in (None, "Financial Services") else ".") if lacking else ""))
    if len(found) > finder.MOST:
        lines.append(f"The first {finder.MOST} by name are shown.")
    lines.append("From the last yearly filing, in the order of the alphabet. A filter, not a signal: nobody has shown here that such companies do better.")
    return Card("Companies that fit", lines, found.head(finder.MOST) if len(found) else None, go=("Open all figures", "pages/Fundamentals.py", {"fundamentals_tab": "Screen"}))


def _compare(desk: Desk, _stock: str | None, asked: Mapping[str, Any]) -> Card:
    """A few companies side by side: price, usual week, filed figures. What cannot be read is blank and named."""
    stocks, rows, missing = asked["stocks"], [], []

    def row(what: str, read: Callable[[str], float]) -> None:
        """One line; a figure that fails is blank."""
        got = {}
        for stock in stocks:
            try:
                got[stock] = read(stock)
            except Exception as exc:
                LOGGER.warning("one figure of a comparison was not read (%s)", type(exc).__name__)
                got[stock] = None
        rows.append({"figure": what, **got})
        if None in got.values():
            missing.append(what)

    def week(stock: str, end: int) -> float:
        """One end of the stock's usual week, in % from the price."""
        found = _found_range(desk, stock)
        return round((found["ends"][5][end] / found["price"] - 1) * 100, 1)
    row("last price", lambda s: round(_last(desk, s)[0], 2))
    row("usual week, lower end %", lambda s: week(s, 0))
    row("usual week, upper end %", lambda s: week(s, 1))
    table = pd.DataFrame(rows)
    try:
        filed = finder.beside(desk.companies(), desk.names, stocks)
        missing += filed.loc[filed[stocks].isna().any(axis=1), "figure"].tolist() if len(filed) else ["the filed figures"]
        table = pd.concat([table, filed], ignore_index=True)
    except Exception as exc:
        LOGGER.warning("the filed figures of a comparison were not read (%s)", type(exc).__name__)
        missing.append("the filed figures")
    kinds = {desk.names[s].get("industry", "") for s in stocks}
    lines = [f"Both are in {next(iter(kinds))}." if len(kinds) == 1 and len(stocks) == 2 else f"All are in {next(iter(kinds))}." if len(kinds) == 1 else "They are in different industries (" + ", ".join(f"{s}: {desk.names[s].get('industry', 'not known')}" for s in stocks) + "): a normal debt or margin differs from one to the other."]
    if missing:
        lines.append("Not known for all: " + ", ".join(missing) + ".")
    lines.append("Facts side by side. They do not say which one will rise more.")
    return Card(" beside ".join(stocks), lines, table, go=_company(stocks[0]))


def _dates(desk: Desk, stock: str | None, _: Mapping[str, Any]) -> Card:
    """Open or closed, holidays, expiry days, and when results or an ex-date are due."""
    import event_calendar
    import safety_filter as safety
    from nifty_session_calendar import cash_session
    today = desk.now.date()
    try:
        stored = {r["kind"]: r["detail"] or {} for r in _rows(desk, safety.LISTS_SQL, (today - dt.timedelta(days=10),)) if r["kind"] in ("results_date", "ex_date")}
    except Exception as exc:          # hours, holidays and expiry days need no database
        LOGGER.warning("results dates not read (%s)", type(exc).__name__)
        stored = {}
    ahead = lambda days: sorted(d for d in (dt.date.fromisoformat(x) for x in days) if d >= today)
    if stock:
        results = ahead(stored.get("results_date", {}).get(stock, ()))
        ex = [(d, w) for d, w in sorted((dt.date.fromisoformat(day), str(words)) for day, words in stored.get("ex_date", {}).get(stock, ())) if d >= today]
        lines = [f"Results: the board meets on **{results[0]:%a %d %b %Y}**." if results else "No results date is on file. Companies tell the exchange a week or two before."] if "results_date" in stored else ["The results dates could not be read."]
        lines.append("A dividend, bonus or split goes only to those who bought before the ex-date." if ex else "No ex-date is on file." if "ex_date" in stored else "The ex-dates could not be read.")
        return Card(f"{stock}: dates", lines, text=[f"{d:%d %b}: {w}" for d, w in ex[:4]], go=_company(stock))
    kind = lambda day: cash_session(day)["kind"]
    after = [today + dt.timedelta(days=n) for n in range(1, 200) if (today + dt.timedelta(days=n)).year <= event_calendar.LAST_SUPPORTED_DAY.year]
    now = desk.now.time()
    if kind(today) == "REGULAR":
        first = "**The market is open** until 15:30." if dt.time(9, 15) <= now < dt.time(15, 30) else "**The market opens today at 9:15** and closes at 15:30." if now < dt.time(9, 15) else "**The market has closed for today** (9:15 to 15:30)."
    else:
        first = "**The market is closed today.**" if kind(today) == "CLOSED" else "**Today has a session with special hours:** see the exchange's notice."
    opens = next((d for d in after if kind(d) != "CLOSED"), None)
    holidays = [d for d in after if d.weekday() < 5 and kind(d) == "CLOSED"][:3]
    expiries = [e for e in event_calendar.nifty_expiry_events() if e.event_at > desk.now]
    month = next((e for e in expiries if "MONTHLY" in e.event_id), None)
    lines = [first + (f" The next session after today is {opens:%a %d %b}" + (", with special hours: see the exchange's notice." if kind(opens) == "SPECIAL" else ".") if opens else " The holiday list of the next year is not loaded here yet.")]
    if holidays:
        lines.append("Next holidays: " + ", ".join(f"{d:%a %d %b %Y}" for d in holidays) + ".")
    if expiries:
        lines.append(f"NIFTY expires next on {expiries[0].event_at:%a %d %b}" + (f"; futures and options of stocks on {month.event_at:%a %d %b}." if month else "."))
    soon = sorted((days[0], s) for s, found in stored.get("results_date", {}).items() if s in desk.names and (days := ahead(found)))
    table = pd.DataFrame([{"results on": d, "stock": s, "company": desk.names[s].get("name", "")} for d, s in soon[:15]]) if soon else None
    if "results_date" not in stored:
        lines.append("The results dates of the companies could not be read just now.")
    if table is not None:
        lines.append(f"The next results of NIFTY 500 companies ({len(soon)} dates on file):")
    return Card("Dates", lines, table)


def _cost(desk: Desk, stock: str | None, asked: Mapping[str, Any]) -> Card:
    """What buying and selling at the same price costs, for shares held and for the same day."""
    if stock is None:
        raise ValueError("Name a stock: the charges grow with its price")
    units = asked.get("units")
    if units is not None and (units < 1 or units != int(units)):
        raise ValueError("Type a whole number of shares, for example 100")
    price, at = _last(desk, stock)
    units = int(units or max(1, round(100_000 / price)))
    rows = []
    for kind in costs.KINDS_OF_SHARES:
        parts = costs.round_trip(kind, price, price, units, 0.0)
        paid = parts["all"] - parts["slippage"]
        rows.append({"kind": kind, "taxes and stamp duty": parts["tax (STT)"] + parts["stamp duty"], "broker, GST and demat": parts["broker"] + parts["GST"] + parts["demat charge"], "exchange": parts["exchange and SEBI"], "all, ₹": paid, "of the purchase, %": paid / (price * units) * 100})
    lines = [f"{units:,} shares at ₹{price:,.2f} ({at:%d %b %H:%M}), bought and sold again: ₹{price * units:,.0f} each way." + ("" if asked.get("units") else " You typed no number: this is about one lakh.")]
    lines.append(f"The broker is taken as ₹{costs.BROKER:,.0f} an order; many take less. Not in it: slippage (the difference between buying and selling price) and the tax on a gain.")
    return Card(f"{stock}: what it costs", lines, pd.DataFrame(rows).round(2), go=("Open the calculator", "pages/Risk_Management.py", {}))


BAN_SQL = """SELECT kind, symbol, trade_date FROM quant_app.exchange_daily_facts WHERE kind IN ('fo_ban', 'fo_ban_file')
AND trade_date = (SELECT max(trade_date) FROM quant_app.exchange_daily_facts WHERE kind = 'fo_ban_file' AND trade_date >= %s) ORDER BY symbol"""
BUSY_SQL = """SELECT trade_date, value::float8 AS delivered, (detail->>'turnover_lacs')::float8 AS lacs FROM quant_app.exchange_daily_facts
WHERE kind = 'delivery' AND symbol = %s AND trade_date >= %s ORDER BY trade_date DESC LIMIT 21"""


def _ban(desk: Desk, _stock: str | None, _: Mapping[str, Any]) -> Card:
    """The newest ban list with its day."""
    rows = _rows(desk, BAN_SQL, (desk.now.date() - dt.timedelta(days=6),))
    if not rows:
        raise ValueError("No ban list of the last days is stored")
    names = [r["symbol"] for r in rows if r["kind"] == "fo_ban"]
    return Card("F&O ban", [f"List of {rows[0]['trade_date']:%a %d %b}: " + (f"**{', '.join(names)}**." if names else "nobody is banned."),
                            "Too many futures and options are open in these. New positions are not allowed until that has gone down; old ones may be closed. The shares themselves can be traded."])


def _busy(desk: Desk, stock: str, _: Mapping[str, Any]) -> Card:
    """The last day's trading and delivery against the 20 days before."""
    rows = [r for r in _rows(desk, BUSY_SQL, (stock, desk.now.date() - dt.timedelta(days=45))) if r["lacs"]]
    if len(rows) < 11:
        raise ValueError("Too few stored days to say what is usual")
    last, before = rows[0], rows[1:]
    usual, delivered = sum(r["lacs"] for r in before) / len(before), sum(r["delivered"] for r in before) / len(before)
    return Card(f"{stock}: how much was traded", [f"On {last['trade_date']:%a %d %b} shares for ₹{last['lacs'] / 100:,.0f} crore changed hands, **{last['lacs'] / usual:.1f} times** its usual day (₹{usual / 100:,.0f} crore, the {len(before)} days before).",
                                                   f"**{last['delivered']:.0f}%** of them were taken home (delivery); usually {delivered:.0f}%.",
                                                   "A busy day says that something happened, not what comes next: heavy volume did not help any signal tested here."], go=_company(stock))


def _page(_desk: Desk, _stock: str | None, asked: Mapping[str, Any]) -> Card:
    """The door to a page."""
    page = asked["page"]
    return Card(f"Where to find it: {helper.title_of(page)}", [helper.PAGES[page][0].upper() + helper.PAGES[page][1:] + "."], go=("Open it", page, {}))


MAKE: dict[str, Callable[[Desk, Any, Mapping[str, Any]], Card]] = {"price": _price, "range": _range, "size": _size, "check": _check, "careful": _careful, "lists": _lists, "news": _news, "owners": _owners, "ai": _ai, "note": _note,
                                                                   "today": _today, "weak": _weak, "proven": _proven, "counting": _counting, "page": _page, "market": _market, "screen": _screen, "compare": _compare, "dates": _dates, "cost": _cost, "ban": _ban, "busy": _busy, "touch": _touch}


def make(asked: Mapping[str, Any], desk: Desk) -> Card:
    """One card. A failure is a card too: ValueError in its own words (a figure is missing), anything else by its kind only."""
    stock = asked.get("stock")
    title = f"{stock + ': ' if stock else ''}{helper.CARDS[asked['card']].split(':')[0]}"
    try:
        return MAKE[asked["card"]](desk, stock, asked)
    except ValueError as exc:
        return Card(title, [f"{exc}."])
    except Exception as exc:
        LOGGER.warning("card %s not made (%s)", asked["card"], type(exc).__name__)
        return Card(title, [f"Could not be read just now ({type(exc).__name__})."])
