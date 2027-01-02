"""Stop for today: the owner's own losses of the day, the week and the month against the limits in his settings, and a day's pause after two losses in a row.

Failure model (written before the code):
- A loss counted twice: each window counts a trade once, as ended (its whole result) or as open (its move inside the window), never both.
- A loss before costs looks smaller than it is: ended trades are counted after taxes, charges and broker. Open ones are not left yet, so theirs are not counted, and the page says so.
- A trade closed without a price, or an open one without a price now, is not "no loss": it is counted and said.
- Trades the journal does not know (futures, options, another broker): the owner types the day's figure. It says when nothing was typed.
- Unread data is not "you may go on": the reader raises and the page says that nothing is known.
- No money in the settings: no limit can be worked out, and that is said.
- Two limits reached at once: the one that ends last is named, which near the end of a month is the week's.
- "Two losses in a row" from a trade without a price: not known, so no pause is claimed; the missing price is said anyway. Typed figures are days, not trades: they are not in the count.
- Read as a lock: the app sends no orders and cannot hold one back at the broker; every text says so.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import logging
import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

import streamlit as st

import equity_positions as journal
import my_settings
import trade_cost as costs

LOGGER = logging.getLogger("loss_limit")
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
DELIVERY, SAME_DAY = tuple(costs.KINDS)[:2]
NEAR = 2 / 3          # from this share of a limit on the page warns
PAUSE = dt.timedelta(days=1)
NAMED = {"day": "today", "week": "this week", "month": "this month"}


def windows(today: dt.date) -> dict[str, dt.date]:
    """The first day of each window."""
    return {"day": today, "week": today - dt.timedelta(days=today.weekday()), "month": today.replace(day=1)}


def over(today: dt.date) -> dict[str, dt.date]:
    """The first day after each window."""
    return {"day": today + dt.timedelta(days=1), "week": windows(today)["week"] + dt.timedelta(days=7), "month": (today.replace(day=1) + dt.timedelta(days=32)).replace(day=1)}


def _day(moment: dt.datetime) -> dt.date:
    """The Indian day of a stored time."""
    return moment.astimezone(IST).date()


def ended_result(row: Mapping[str, Any]) -> float | None:
    """What an ended share trade of the journal made after costs; None when it was closed without a price."""
    if row["exit_price"] is None:
        return None
    entry, leave, units = float(row["entry_price"]), float(row["exit_price"]), int(row["quantity"])
    kind = SAME_DAY if _day(row["recorded_at"]) == _day(row["closed_at"]) else DELIVERY
    parts = costs.round_trip(kind, entry, leave, units, 0.0)
    return (leave - entry) * units - (parts["all"] - parts["slippage"])          # the prices he got hold the slippage already


def second_loss(done: Iterable[tuple[dt.datetime, float | None]]) -> dt.datetime | None:
    """When the second of two losses in a row was taken, if the last two ended trades were losses. `done`: (when it ended, its result after costs or None)."""
    last = sorted(done, key=lambda x: x[0])[-2:]
    return last[-1][0] if len(last) == 2 and all(made is not None and made < 0 for _, made in last) else None


def figures(ended: Iterable[Mapping[str, Any]], held: Iterable[Mapping[str, Any]], typed: Mapping[dt.date, Any], prices: Mapping[str, Mapping[str, float]], today: dt.date) -> dict[str, Any]:
    """{"day", "week", "month": rupees won or lost; "parts": where they come from; "unpriced", "no_price": names that are missing; "typed_today": whether a figure was typed; "second_loss"}.
    `prices`: {symbol: {"last", "day", "week", "month"}}, the last price and the closes before each window."""
    ended, starts = list(ended), windows(today)
    known, lacking = [], []
    for r in held:          # a new listing has no close before the window: none is needed when it was bought inside it
        usable = r["ticker"] in prices and all(_day(r["recorded_at"]) >= begun or name in prices[r["ticker"]] for name, begun in starts.items())
        (known if usable else lacking).append(r)
    out: dict[str, Any] = {"parts": {}, "typed_today": bool(typed.get(today)), "unpriced": sorted({r["ticker"] for r in ended if _day(r["closed_at"]) >= min(starts.values()) and r["exit_price"] is None}),
                           "no_price": sorted({r["ticker"] for r in lacking}), "second_loss": second_loss((r["closed_at"], ended_result(r)) for r in ended)}
    for name, begun in starts.items():
        gone = sum(result for r in ended if _day(r["closed_at"]) >= begun and (result := ended_result(r)) is not None)
        still = sum((prices[r["ticker"]]["last"] - (float(r["entry_price"]) if _day(r["recorded_at"]) >= begun else prices[r["ticker"]][name])) * int(r["quantity"]) for r in known)
        other = sum(float(v) for d, v in typed.items() if begun <= d <= today)
        out["parts"][name], out[name] = {"ended": gone, "open": still, "typed": other}, gone + still + other
    return out


def state(found: Mapping[str, Any], choices: Mapping[str, Any], now: dt.datetime) -> dict[str, Any]:
    """The figures against the limits in `choices` (the usual ones where it has none): {"stop": the windows whose limit is reached, the one that ends last at the end, "near": those close to it, "limits", "until": the first day after each window,
    "left": rupees until the first limit, "trades_left": whole trades at the usual risk that fit into it, "pause": the end of the pause after two losses, or None}."""
    mine = {k: usual for k, (usual, _, _) in my_settings.CHOICES.items()} | dict(choices)
    capital, until = float(mine["sb_investment_capital"]), over(_day(now))
    if not (math.isfinite(capital) and capital > 0):
        raise ValueError("Enter your money in Settings first: the limits are a share of it")
    limits = {name: capital * float(mine[f"sb_max_{name}_loss_pct"]) / 100.0 for name in until}
    left = {name: limits[name] + found[name] for name in limits}
    risk = capital * float(mine["sb_max_risk_pct"]) / 100.0
    pause = found["second_loss"] + PAUSE if mine["sb_pause_after_two"] and found.get("second_loss") else None
    first = max(min(left.values()), 0.0)
    return {**found, "capital": capital, "limits": limits, "left": first, "stop": sorted((n for n in limits if left[n] <= 1e-9), key=until.__getitem__), "near": [n for n in limits if left[n] > 1e-9 and -found[n] >= NEAR * limits[n]],
            "trades_left": int(first / risk + 1e-9), "risk": risk, "until": until, "pause": pause if pause and pause > now else None}


def _rupees(amount: float) -> str:
    """+₹1,250, -₹48 or ₹0."""
    return f"{'-' if round(amount) < 0 else '+' if round(amount) else ''}₹{abs(round(amount)):,}"


def words(now: Mapping[str, Any]) -> tuple[str, str]:
    """(error, warning or success; the sentence)."""
    own = "Getting out of open trades is always allowed. The app cannot hold back an order at your broker: this is your own rule."
    until = f"{now['pause'].astimezone(IST):%a %-d %b, %H:%M}" if now["pause"] else ""
    if now["stop"]:
        when = now["stop"][-1]
        then = {"day": "the next trading day", "week": "Monday", "month": f"{now['until']['month']:%-d %B}"}[when]
        if until and _day(now["pause"]) >= now["until"][when]:          # the pause outlasts the stop
            then = f"{until}, because your last two trades were both losses as well"
        return "error", f"**Stop for {NAMED[when]}.** You have lost ₹{-now[when]:,.0f} {NAMED[when]}, and your limit is ₹{now['limits'][when]:,.0f}. No new trade until {then}. {own}"
    if now["pause"]:
        return "error", f"**Pause until {until}.** Your last two trades both ended with a loss. After two in a row you take a day off before the next one. {own} You can switch the pause off in Settings."
    text = f"Today {_rupees(now['day'])}, this week {_rupees(now['week'])}, this month {_rupees(now['month'])}. "
    more = f"₹{now['left']:,.0f} are left until your limit: {now['trades_left']} more losing {'trade' if now['trades_left'] == 1 else 'trades'} at ₹{now['risk']:,.0f} each."
    if unknown := [*now["unpriced"], *now["no_price"]]:
        return "warning", f"**Not all is known.** Without {', '.join(unknown)}: {text}{more} Look at {'it' if len(unknown) == 1 else 'them'} yourself before the next trade."
    return ("warning", f"**Close to your limit.** {text}{more}") if now["near"] or not now["trades_left"] else ("success", f"**You may trade.** {text}{more}")


def gaps(now: Mapping[str, Any]) -> str:
    """What the figures do not hold, or an empty text."""
    lines = []
    if now["unpriced"]:
        lines.append(f"Closed without a price, so not counted: {', '.join(now['unpriced'])}.")
    if now["no_price"]:
        lines.append(f"Open, but its price could not be read: {', '.join(now['no_price'])}.")
    if not now["typed_today"]:
        lines.append("No result of other trades was typed for today.")
    return " ".join(lines)


def practice_figures(trades: Sequence[Mapping[str, Any]], today: dt.date) -> dict[str, Any]:
    """The same figures for the ended practice trades; open ones are not in them."""
    import practice
    done = [(t["left_at"], practice.result(t, float(t["leave"]), _day(t["left_at"]))["after"]) for t in trades if t["left_at"] is not None]
    return {name: sum(after for at, after in done if _day(at) >= begun) for name, begun in windows(today).items()} | {"unpriced": [], "no_price": [], "typed_today": True, "second_loss": second_loss(done)}


def practice_line(where: Any, trades: Sequence[Mapping[str, Any]], now: dt.datetime, choices: Mapping[str, Any]) -> None:
    """The same rule for the pretend money: only when a limit is near or reached."""
    try:
        kind, text = words(state(practice_figures(trades, _day(now)), choices, now))
    except ValueError:
        return
    if kind != "success":
        getattr(where, kind)("Pretend money, ended trades: " + text + " Practise the rule too.")


def prices_of(keys: Mapping[str, str], today: dt.date, bars: Callable[[str], Any], quotes: Callable[[Mapping[str, str]], Mapping[str, Any]], begun_trading: bool) -> dict[str, dict[str, float]]:
    """{symbol: {"last", "day", "week", "month"}} for {symbol: instrument key}; what cannot be read is missing. `begun_trading`: today's trading has begun, so without a quote yesterday's close is not the price now."""
    out: dict[str, dict[str, float]] = {}
    found = quotes(keys) if keys else {}
    for symbol, key in keys.items():
        try:
            closes = bars(key)["Close"].dropna()
            days = [d.date() for d in closes.index]
            before = {name: float(earlier.iloc[-1]) for name, begun in windows(today).items() if len(earlier := closes[[d < begun for d in days]])}
            last = found.get(symbol, {}).get("last_price")
            if not isinstance(last, (int, float)) or isinstance(last, bool) or not last > 0:
                if begun_trading and days[-1] < today:
                    continue
                last = closes.iloc[-1]
            out[symbol] = {"last": float(last), **before}
        except Exception as exc:
            LOGGER.warning("an open position has no price (%s)", type(exc).__name__)
    return out


def _book(url: str) -> journal.PositionRepository:
    """The journal through the app's restricted role."""
    from production_repository import ProductionRepository
    return journal.PositionRepository(ProductionRepository(url, schema_mode="validate", enforce_restricted_role=True))


def _owner() -> str:
    """The owner's id."""
    return journal.owner_of(st.secrets.get("positions", {}).get("owner_key"))


@st.cache_data(ttl=60, show_spinner=False)
def _read(today_iso: str, identity: str, _url: str, _token: str) -> dict[str, Any]:
    """The figures of the journal and the typed results, kept a minute; a failure raises, so it is never kept."""
    import intraday_view as live
    import page_stocks
    import scan_guard as guard
    today, book, owner = dt.date.fromisoformat(today_iso), _book(_url), _owner()
    held, ended, typed = book.list_open(owner), book.list_closed(owner), book.day_results(owner, min(windows(today).values()))
    gone = {r["position_id"] for r in ended}
    held = [r for r in held if r["position_id"] not in gone]          # ended in another tab between the two readings
    keys: dict[str, str] = {}
    if held and _token:
        members = page_stocks.members(_url)
        keys = {r["ticker"]: "NSE_EQ|" + members[r["ticker"]]["isin"] for r in held if r["ticker"] in members}

    def quotes(wanted: Mapping[str, str]) -> Mapping[str, Any]:
        """The last prices, or nothing around a scan when the pages have had their share."""
        at = dt.datetime.now(IST)
        if guard.blocked(at):
            return {}
        guard.note(at)
        return live.fetch(_token, wanted).get("quotes", {})
    clock = dt.datetime.now(IST)
    return figures(ended, held, typed, prices_of(keys, today, lambda key: page_stocks.bars(key, today_iso, _token, _url), quotes, clock.weekday() < 5 and clock.time() >= dt.time(9, 15)), today)


def forget() -> None:
    """The journal has changed: read it again."""
    _read.clear()


def current(url: str, token: str, now: dt.datetime, choices: Mapping[str, Any]) -> dict[str, Any]:
    """The owner's state now. Raises when it cannot be read; ValueError in plain words without money or database."""
    if not url.startswith(("postgresql://", "postgres://")):
        raise ValueError("The database is not configured on this server, so your trades are not known")
    found = _read(now.astimezone(IST).date().isoformat(), hashlib.sha256(url.encode("utf-8")).hexdigest()[:16], url, token)
    return state(found, choices, now)


def line(where: Any, url: str, token: str, now: dt.datetime, choices: Mapping[str, Any] | None = None, *, quiet: bool = False) -> dict[str, Any] | None:
    """Say the state in one line at `where` (Home, position size). `quiet`: only when it is near a limit or over it, or cannot be read. What cannot be read is said, never shown as "you may trade"."""
    try:
        choices = choices or my_settings.current(st.session_state, lambda: _book(url).choices(_owner()))
        found = current(url, token, now, choices)
    except Exception as exc:
        if not isinstance(exc, ValueError):
            LOGGER.warning("loss limits not read (%s)", type(exc).__name__)
        where.caption(f"Loss limits: {exc}." if isinstance(exc, ValueError) else f"Your loss limits could not be read ({type(exc).__name__}): this says nothing about whether you may trade.")
        return None
    kind, text = words(found)
    if not quiet or kind != "success":
        getattr(where, kind)(text)
    return found


def show(url: str, token: str, now: dt.datetime, choices: Mapping[str, Any]) -> None:
    """The whole tab: the state, where it comes from, and the field for trades the journal does not know."""
    today = now.astimezone(IST).date()
    st.write("Your own rule against the worst days: when a limit is reached, no new trade, and a day's pause after two losses in a row. It counts the shares you recorded under My positions, and what you type here for futures, options or another broker.")
    if said := st.session_state.pop("limit_said", None):
        st.success(said)
    found = line(st, url, token, now, choices)
    if found:
        *each, last = st.columns(4)
        for place, (name, said) in zip(each, NAMED.items(), strict=True):
            place.metric(said.capitalize(), _rupees(found[name]), f"limit ₹{found['limits'][name]:,.0f} ({100 * found['limits'][name] / found['capital']:g}%)", delta_color="off", delta_arrow="off")
        last.metric("Losing trades still allowed", found["trades_left"], f"₹{found['risk']:,.0f} each", delta_color="off", delta_arrow="off")
        st.dataframe([{"window": NAMED[n], "ended, after costs ₹": round(p["ended"]), "open, move so far ₹": round(p["open"]), "typed ₹": round(p["typed"])} for n, p in found["parts"].items()], hide_index=True, width="stretch")
        if missing := gaps(found):
            st.caption(missing)
    with st.form("limit_form"):
        x, y, z = st.columns(3)
        day = x.date_input("Day", value=today, min_value=min(windows(today).values()), max_value=today, key="limit_day")
        way = y.radio("My other trades that day ended with a", ["loss", "gain"], horizontal=True, key="limit_way")
        amount = z.number_input("of ₹ (after costs)", min_value=0.0, max_value=1e9, value=0.0, step=100.0, key="limit_amount", help="All other trades of that day together. A new figure takes the place of the earlier one; 0 takes it back.")
        if st.form_submit_button("Keep this figure"):
            try:
                with st.spinner("Keeping it"):
                    _book(url).keep_day_result(_owner(), day, -round(amount, 2) if way == "loss" else round(amount, 2))
            except Exception as exc:
                LOGGER.warning("a day's result was not stored (%s)", type(exc).__name__)
                st.error(str(exc) if isinstance(exc, journal.PositionError) else f"It could not be kept ({type(exc).__name__}).")
            else:
                forget()
                st.session_state["limit_said"] = f"Kept for {day:%d %b}: {way} of ₹{amount:,.0f}."
                st.rerun()
    st.caption("The limits stand in Settings (page Options, futures, screener). Day: trades you ended today, and how open ones moved today. Week and month: the same since Monday and since the 1st. The pause counts trades under My positions, not the figures typed here. Taxes and charges of open trades are not in it yet. "
               "3% a day, 6% a week, 10% a month and the pause are starting values from common practice, not tested rules. The app sends no orders, so it cannot stop one: keeping the limit is up to you.")
