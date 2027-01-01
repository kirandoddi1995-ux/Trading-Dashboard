"""Risk management page: position size from a stop, open-risk heat, portfolio volatility / VaR / drawdown with market stress and alternative weights, an exit-rule replay, an option strategy calculator and a backtest luck check.
Calculators only: nothing here places an order, reads an account or scores a stock. Every number comes from what is typed, from daily closes read from Upstox on request, or, for the margin estimate,
from the exchange's stored daily parameters or the stored ranges of the stock, read through the app's restricted role in a READ ONLY transaction.

Security: Streamlit runs each page as its own script, so this page signs the user in itself, with the app's own gate, before reading anything (a page without it would be open to anyone with the link)."""
import streamlit as st

st.set_page_config(layout="wide", page_title="Risk management")

from deployment_security import require_streamlit_auth  # noqa: E402

require_streamlit_auth(st)

import datetime as dt  # noqa: E402
import logging  # noqa: E402
import hashlib  # noqa: E402
import math  # noqa: E402
import os  # noqa: E402

import pandas as pd  # noqa: E402

import intraday_view as live  # noqa: E402
import opening_range as orb  # noqa: E402
import one_company as oc  # noqa: E402
import one_trade  # noqa: E402
import option_strategy as strategy  # noqa: E402
import practice  # noqa: E402
import page_stocks  # noqa: E402
import factor_view  # noqa: E402
import loss_limit  # noqa: E402
import risk_lab as lab  # noqa: E402
import risk_tabs  # noqa: E402
import risk_view as rv  # noqa: E402
import candle_relay  # noqa: E402
import scan_guard as guard  # noqa: E402
import app_menu  # noqa: E402
import equity_positions  # noqa: E402
import my_settings  # noqa: E402
import span_margin as margin  # noqa: E402
import touch_chance  # noqa: E402
import trade_cost as costs  # noqa: E402
import stock_ranges  # noqa: E402
from daily_candles import NIFTY_KEY  # noqa: E402
from production_repository import ProductionRepository  # noqa: E402

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
LOGGER = logging.getLogger("risk_page")
HISTORY_DAYS = 900                      # about 3.5 years of sessions for the volatility, VaR and drawdown
MAX_STOCKS = 15
STALE_DAYS = 10
MAX_BYTES = 5_000_000


def _secret(*names: str) -> str:
    """The first configured server-side value (same order as app.py); never shown or put in a widget."""
    for name in names:
        value = os.environ.get(name)
        if not value:
            try:
                value = st.secrets.get(name, "")
            except Exception:
                value = ""
        if value:
            return str(value)
    return ""


@st.cache_data(ttl=900, show_spinner=False)
def _bars(key: str, today_iso: str, _token_value: str) -> pd.DataFrame:
    """One instrument's daily bars (High / Low / Close), kept for 15 minutes (the token is left out of the cache key)."""
    return page_stocks.daily([key], _token_value, _secret("DATABASE_URL"), HISTORY_DAYS, dt.date.fromisoformat(today_iso))(key)


@st.cache_data(ttl=900, show_spinner=False)
def _minutes(key: str, day_iso: str, _token_value: str) -> pd.DataFrame:
    """One stock's minute bars of one past day; read within the share of `scan_guard`."""
    return guard.guarded(lambda k: orb.fetch_minutes(candle_relay.client(_secret("DATABASE_URL")), _token_value, k, dt.date.fromisoformat(day_iso), now=dt.datetime.now(IST)), key, attempts=1)


def _gap_days(gaps: list, key: str, short: bool) -> None:
    """For each exit forced by a day that opened past the stop: what waiting for the first 15 minutes would have done. One request a day; a day that cannot be read is said, the rest of the replay stays."""
    rows, failed = [], []
    for name, day, stop, opened in gaps:
        try:
            if day < orb.FIRST_DAY:
                raise ValueError(f"minute prices begin in {orb.FIRST_DAY:%B %Y}")
            rows.append({"rules": name, "day": day.isoformat(), "stop": stop, "out at the open": opened, **orb.gap_wait(_minutes(key, day.isoformat(), token), stop, opened, short=short)})
        except guard.ScanWindowOpen:
            failed.append("the live scan needs Upstox for the next ten minutes")
        except ValueError as exc:
            failed.append(f"{day}: {exc}")
        except Exception as exc:
            failed.append(f"{day}: {type(exc).__name__}")
    st.write("The price opened past the stop. Leaving at that open, against waiting for the first 15 minutes (9:15 to 9:30):")
    if rows:
        st.dataframe(pd.DataFrame(rows).rename(columns={"better_pct": "better than the open by %"}).round(2), hide_index=True, width="stretch")
    if failed:
        st.caption("Not worked out: " + "; ".join(dict.fromkeys(failed)) + ".")


@st.cache_resource(show_spinner=False)
def _repository(url: str) -> ProductionRepository:
    return ProductionRepository(url, schema_mode="validate", enforce_restricted_role=True)


def _stored_choices() -> dict:
    """The owner's stored money and limits; an error when there is no database or no owner."""
    key = st.secrets.get("positions", {}).get("owner_key")
    return equity_positions.PositionRepository(_repository(_secret("DATABASE_URL"))).choices(equity_positions.owner_of(key))


@st.cache_data(ttl=900, show_spinner=False)
def _parameters(_url: str, identity: str, today_iso: str) -> dict:
    """The exchange's stored margin parameters, kept 15 minutes."""
    return margin.read(_repository(_url), dt.date.fromisoformat(today_iso))


@st.cache_data(ttl=900, show_spinner=False)
def _range(_url: str, identity: str, symbol: str) -> dict | None:
    """The stock's newest stored ranges, kept 15 minutes."""
    repo = _repository(_url)
    repo.ensure_schema()
    with repo.connect() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        return stock_ranges.one(conn, symbol)


def _charges(r: dict, kind: str, direction: str, entry: float, lot: int, slip: float) -> None:
    """What the sized trade costs when it ends at its stop, what that means, and its parts."""
    if kind == costs.OWN or not r["qty"]:
        return
    units = r["qty"] * lot
    ends = lambda leave: (entry, leave) if direction == "long" else (leave, entry)
    parts, won = (costs.round_trip(kind, *ends(leave), units, slip) for leave in (r["stop"], r["target"]))
    gross = abs(r["target"] - entry) * units
    move, reward = costs.break_even(kind, direction, entry, units, slip), gross - won["all"]
    needed = "Costs are larger than the whole price: it cannot earn." if move is None else f"The price must move ₹{move:,.2f} your way before you earn anything."
    ends_at = f"After costs the reward is {reward / r['rupees_at_risk']:.2f} times the risk." if reward > 0 else "**The costs are larger than the gain at the target.**"
    st.markdown(f"**What it costs:** about ₹{parts['all']:,.0f} to buy and sell, {parts['all'] / (entry * units) * 100:.2f}% of the position. {needed} {ends_at}")
    if reward > 0:
        rate = st.number_input("Income tax (% of the gain)", min_value=0.0, max_value=60.0, value=costs.tax_rate(kind), step=1.0, key=f"size_tax_{costs.tax_rate(kind):.0f}",
                               help="Shares sold within 12 months: 20% and 4% cess. Same day, futures and options count as business income: your own slab. The highest slab stands here until you change it.")
        tax = costs.tax_on(kind, gross, won, float(rate))
        st.markdown(f"**At the target:** ₹{gross:,.0f} before costs, ₹{reward:,.0f} after costs, **₹{reward - tax:,.0f} after income tax**. To come out even over many trades (no gain, so no tax) it must win about {100 * r['rupees_at_risk'] / (r['rupees_at_risk'] + reward):.0f} times in 100.")
    with st.expander("The parts"):
        st.dataframe(pd.DataFrame([(k, round(v, 2)) for k, v in parts.items() if v], columns=["charge", "INR"]), hide_index=True)
        st.caption(f"Rates since {costs.SINCE}. Broker taken as ₹{costs.BROKER:.0f} an order; yours may take less. Slippage is what stands in the field above. Income tax is worked out on the whole year's gains and losses, without surcharge; one trade is only a part of it. Not tax advice; other rules hold for someone who is not resident in India.")


def _take_price() -> None:
    """The stock was chosen: put its last price into the entry field and a stop 5% away into the stop field. Why nothing was filled in stands under the stock."""
    symbol, say = st.session_state.get("size_symbol"), lambda text: st.session_state.__setitem__("size_taken", text)
    if not symbol:
        return say(None)
    at = dt.datetime.now(IST)
    if not token or guard.blocked(at):
        found = {"error": "the live scan needs Upstox for the next ten minutes" if token else "no Upstox token on this server"}
    else:
        guard.note(at)
        found = live.fetch(token, {symbol: "NSE_EQ|" + members[symbol]["isin"]})
    last = found.get("quotes", {}).get(symbol, {}).get("last_price")
    if isinstance(last, bool) or not isinstance(last, (int, float)) or not math.isfinite(last) or last <= 0:
        return say(f"Its price could not be read ({found.get('error', 'no answer for this stock')}): type the entry and the stop yourself.")
    away = 0.95 if st.session_state.get("size_dir", "long") == "long" else 1.05
    st.session_state["size_entry"], st.session_state["size_stop"], st.session_state["atr_symbol"] = round(float(last), 2), round(float(last) * away, 2), symbol
    quote = found["quotes"][symbol]
    try:
        traded = f"{dt.datetime.fromtimestamp(int(quote['last_trade_time']) / 1000.0, IST):%d %b, %H:%M}"
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        traded = "a time not given"
    say(f"{symbol}: last price ₹{last:,.2f}, traded {traded}" + ("" if live.trading_now(quote, at) else " (the market is closed or it has not traded today)") + ". The stop is only set 5% away to begin with: change it to where you would really get out.")


def _measure(symbol: str, key: str, entry: float, units: int) -> None:
    """Button: read the stock's order book now and put what this many shares would pay into the slippage field. The reason stands on the page when it cannot be read."""
    say = lambda text: st.session_state.__setitem__("size_book", (symbol, entry, units, text))
    at = dt.datetime.now(IST)
    if not token:
        return say("The Upstox token is not configured on the server.")
    if guard.blocked(at):
        return say(guard.SAID)
    guard.note(at)
    found = live.fetch(token, {symbol: key})
    quote = found.get("quotes", {}).get(symbol)
    if quote is None:
        return say(f"The order book could not be read ({found.get('error', 'no answer for this stock')}).")
    if not live.trading_now(quote, at):
        return say("There is no order book now: it is open from 9:15 to 15:30 on trading days.")
    try:
        book = costs.book_cost(quote.get("depth") or {}, units)
    except ValueError as exc:
        return say(f"Not measured: {exc}.")
    if abs(entry / book["middle"] - 1.0) > 0.2:
        return say(f"{symbol} stands at ₹{book['middle']:,.2f}, far from the entry price above. Type an entry near it first, or the number of shares means nothing.")
    slip = math.ceil(book["slippage_pct"] * 100) / 100
    st.session_state["size_slip"] = min(slip, 5.0)
    text = f"Measured at {at:%H:%M:%S} in the order book of {symbol}: best buyer and seller are {book['spread_pct']:.2f}% apart, and {units:,} shares would pay about {slip:.2f}% a side. That now stands in the slippage field."
    return say(text + (f" Only {book['seen']:.0%} of your shares are visible in the five best prices, so the true figure is higher: buy in parts." if book["seen"] < 1 else ""))


def _beside_range(symbol: str, entry: float, stop: float, target: float) -> None:
    """The stop and the target of the trade above against the stock's usual moves, or why there is nothing to compare."""
    url = _secret("DATABASE_URL")
    if not url.startswith(("postgresql://", "postgres://")):
        st.info("No comparison: the research database is not configured on the server.")
        return
    try:
        found = _range(url, hashlib.sha256(url.encode("utf-8")).hexdigest()[:16], symbol)
    except Exception as exc:
        st.warning(f"The stock's range could not be read ({type(exc).__name__}).")
        return
    if not found:
        st.info(f"No range is stored for {symbol}: they are made every trading morning, for NIFTY 500 stocks with a year of prices.")
        return
    if abs(entry / found["price"] - 1.0) > 0.2:
        st.warning(f"{symbol} closed at {found['price']:,.2f} on {found['day']:%d %b %Y}, far from the entry of {entry:,.2f} typed above. No comparison: type the prices of {symbol}.")
        return
    table = rv.beside_range(found, entry, stop, target)
    st.dataframe(table, hide_index=True, width="stretch", column_config={c: st.column_config.NumberColumn(format="%.2f") for c in ("usually ends from", "to")})
    if touched := touch_chance.said(found, entry, stop, target):
        st.markdown(touched)
    if (dt.date.fromisoformat(today) - found["day"]).days > STALE_DAYS:
        st.warning(f"This range is old: it was made from the close of {found['day']:%d %b %Y}. The stock may move more or less by now.")
    if table["your stop is"].iloc[0] == "inside":
        st.warning("The stop is inside one ordinary day: it can be hit without anything having happened. A wider stop with a smaller size keeps the same rupees at risk.")
    if table["your target is"].iloc[-1] == "outside":
        st.info("The target is further than the stock usually gets in a month: fewer than 1 in 10 months end beyond it.")
    st.caption(f"Our tested range, counted from your entry, made from the close of {found['day']:%d %b %Y}. 8 of 10 times the price ends inside it, 1 in 10 below, 1 in 10 above. On the way it can go further than where it ends, so a stop is hit more often than these figures say. It tells how far, never which way.")


@st.cache_data(ttl=3600, show_spinner=False)
def _announced(_url: str, identity: str) -> dict:
    """When each company's stored quarters were published, kept an hour; a failure raises, so it is never cached."""
    import fundamentals_view
    return fundamentals_view.read_announced(_repository(_url))


def _results_days(symbol: str) -> tuple[list, str]:
    """(when this stock's results were published, what to say about it)."""
    url = _secret("DATABASE_URL")
    try:
        known = _announced(url, hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]).get(symbol, []) if url.startswith(("postgresql://", "postgres://")) else []
    except Exception as exc:
        return [], f"Results dates could not be read ({type(exc).__name__}): nights before results are not marked."
    return known, "Results dates known here: " + ", ".join(f"{d.astimezone(IST):%d %b %Y}" for d in known) + "." if known else "No results dates are stored for this stock: nights before results are not marked."


def _margin(legs: list, spot: float, days: float, volatility: float) -> None:
    """The margin estimate under the position, or why there is none."""
    url = _secret("DATABASE_URL")
    if not url.startswith(("postgresql://", "postgres://")):
        st.info("No margin estimate: the research database is not configured on the server.")
        return
    try:
        stored = _parameters(url, hashlib.sha256(url.encode("utf-8")).hexdigest()[:16], today)
    except Exception as exc:
        st.warning(f"No margin estimate: the exchange's parameters could not be read ({type(exc).__name__}).")
        return
    if not stored:
        st.info("No margin estimate: the exchange's parameters of the last week are not stored yet (they load each weekday evening).")
        return
    symbols = sorted(stored["scan"], key=lambda s: (s not in margin.INDICES, s))
    symbol = st.selectbox("Underlying", symbols, key="opt_margin_symbol")
    scan = stored["scan"][symbol]
    expires_today = symbol in margin.INDICES and st.checkbox("It expires today", key="opt_margin_expiry", help="The exchange adds 2% on sold index options on their expiry day.")
    if abs(spot / scan[2] - 1.0) > 0.2:
        st.warning(f"{symbol} closed at {scan[2]:,.2f} on {stored['scan_day']}, far from the price of {spot:,.2f} typed above. No margin estimate: a figure would mix the two. Type the legs and the price of {symbol}.")
        return
    if far := margin.far_strikes(legs, scan[2]):
        st.warning(f"{symbol} closed at {scan[2]:,.2f} on {stored['scan_day']}, far from these strikes or traded prices: {', '.join(f'{k:,.2f}' for k in far)}. No margin estimate: type the legs of {symbol}.")
        return
    try:
        need = margin.estimate(legs, symbol=symbol, spot=spot, days=days, volatility_pct=volatility, scan=scan, elm=stored["elm"].get(symbol), expires_today=expires_today)
    except ValueError as exc:
        st.info(f"No margin estimate: {exc}.")
        return
    m1, m2, m3 = st.columns(3)
    m1.metric("SPAN margin", f"{need['span']:,.0f}")
    m2.metric("Extreme loss margin", f"{need['extreme']:,.0f}")
    m3.metric("Margin to keep (estimate)", f"{need['total']:,.0f}")
    days_read = f"{stored['scan_day']}" + ("" if stored["elm_day"] == stored["scan_day"] else f" (extreme loss rates of {stored['elm_day']})")
    st.caption(f"From the exchange's files of {days_read}: {symbol}'s own range is a {scan[0]:.1f}% move each way. The premium of bought options is paid on top. For sold options the figure includes the cost of buying them back; the premium you receive is credited to you. An estimate only: your broker's figure decides. "
               "It uses one volatility for all legs, and leaves out extra margins on very volatile or concentrated stocks, the higher margin near a stock contract's expiry, and the broker's own add-ons.")


@st.cache_data(ttl=900, show_spinner=False, max_entries=5)
def _verdict(content: bytes, tried: int, taxed: float) -> dict:
    """The backtest check of one uploaded file, kept 15 minutes so another widget on the page does not repeat it; a refused file raises and is never kept."""
    table = lab.parse_variants(content.decode("utf-8-sig", errors="replace"))
    found = lab.check_backtest(table, tried)
    best = table.loc[:, [str(c) == found["best"] for c in table]].iloc[:, 0].to_numpy(dtype=float)
    return found | lab.yearly(best, taxed) | {"too_little": lab.too_little(best)}


@st.cache_data(ttl=900, show_spinner=False)
def _replayed(_past, entry: float, stop: float, target: float, sessions: int, units: int, kind: str, slip: float, own: float, marker: str) -> dict:
    """The replays of one plan in figures. `marker` names the stock and its newest day; the past days themselves are left out of the cache key."""
    side = "long" if stop < entry else "short"
    cost = (lambda leave: own) if kind == costs.OWN else (lambda leave: costs.per_unit(kind, side, entry, leave, units, slip))
    return one_trade.told(one_trade.play(_past, entry, stop, target, sessions), entry, side == "long", units, cost)


def _play(symbol: str, entry: float, stop: float, target: float, units: int, kind: str, slip: float, own: float) -> None:
    """Plays the trade above 10,000 times on the stock's own past days, once asked."""
    st.markdown("**This trade, played 10,000 times**")
    if kind.startswith("Option"):
        st.caption("Not for options: the price of an option does not move like its stock.")
        return
    if units <= 0:
        st.caption("Needs a trade of at least one share.")
        return
    same_day = kind == costs.KINDS_OF_SHARES[1]
    sessions = 1 if same_day else int(st.number_input("Leave at the latest after this many sessions", min_value=1, max_value=60, value=10, step=1, key="play_sessions"))
    asked = (symbol, entry, stop, target, units, kind, slip, own, sessions)
    if st.button("Play it", key="play_go", help="Uses the stock's own daily prices of about two years. Nothing is bought.") and _ready(token, now):
        st.session_state["played"] = asked
    if st.session_state.get("played") != asked:
        st.caption("Shows how often the stop came first, how often the target, and what was left after costs.")
        return
    try:
        bars, _ = oc.usable_bars(_bars("NSE_EQ|" + members[symbol]["isin"], today, token))
        past = one_trade.moves(bars, same_day)
        last = float(bars["Close"].iloc[-1])
        if abs(entry / last - 1.0) > one_trade.FAR:
            st.warning(f"{symbol} closed at {last:,.2f}, far from the entry of {entry:,.2f} typed above: type the prices of {symbol}.")
            return
        found = _replayed(past, entry, stop, target, sessions, units, kind, slip, own, f"{symbol} {bars.index[-1]}")
    except guard.ScanWindowOpen:
        st.info(guard.SAID)
    except PermissionError:
        st.error("Upstox rejected the server's token: prices are unavailable until it is renewed.")
    except ValueError as exc:
        st.warning(f"Not played: {exc}.")
    except Exception as exc:
        st.error(f"Daily prices could not be read for {symbol} ({guard.reason(exc)}).")
    else:
        one_trade.show(st, found, sessions, same_day)


def _ready(token: str, now: dt.datetime) -> bool:
    """True when prices may be read now; otherwise says why on the page (no token, or the live scan holds the shared Upstox quota)."""
    if not token:
        st.warning("The Upstox token is not configured on the server: prices are unavailable.")
        return False
    if guard.blocked(now):
        st.info(guard.SAID)
        return False
    return True


@st.cache_data(ttl=1800, show_spinner=False)
def _styles(today_iso: str, _url: str) -> pd.DataFrame:
    """The daily returns of the exchange's style indices from the stored closes, kept half an hour."""
    return factor_view.read(_repository(_url), dt.date.fromisoformat(today_iso) - dt.timedelta(days=HISTORY_DAYS))


def _factors(rets: pd.DataFrame, held: dict) -> None:
    """What moves this portfolio: the factor model, or the reason why it is not shown."""
    st.subheader("What moves this portfolio")
    try:
        found = factor_view.fit(rets, held, _styles(today, _secret("DATABASE_URL")))
    except ValueError as exc:
        st.info(f"Not shown: {exc}.")
        return
    except Exception as exc:
        LOGGER.warning("style indices not read (%s)", type(exc).__name__)
        st.info(f"Not shown: the stored index closes could not be read ({type(exc).__name__}).")
        return
    st.markdown("\n".join(f"- {point}" for point in factor_view.words(found, rets.shape[1])))
    st.dataframe(factor_view.shown(found), hide_index=True, width="stretch", column_config={"lean": st.column_config.NumberColumn(format="%+.2f"), "share of the ups and downs %": st.column_config.NumberColumn(format="%.0f")})
    if rets.shape[1] > 1:
        with st.expander("Each stock"):
            st.dataframe(found["stocks"].round(2), width="stretch")
            st.caption("The portfolio's lean is the average of these, weighted by money.")
    st.caption(f"A factor model on {found['sessions']} sessions, {found['first']:%d %B %Y} to {found['last']:%d %B %Y}, with the exchange's own indices for each style. It explains what happened; it does not say what comes next. \"Not clear\" means chance could explain it.")


def _falls(found: dict, total: float) -> None:
    """The deepest falls of the portfolio from a top, each on its own."""
    st.markdown("**Its worst falls from a top**")
    if not found["falls"]:
        st.write("No fall in this history.")
        return
    a, b, c = st.columns(3)
    worst = found["falls"][0]["depth_pct"]          # not a mean: beside one long deep fall the others are small, and a mean of them looks mild
    a.metric("The deepest", f"{worst:.1f}%", f"₹{worst / 100 * total:,.0f} on ₹{total:,.0f}", delta_color="off", delta_arrow="off")
    b.metric("Worst 5% of the days", f"{found['cdar95_pct']:.1f}%", "below the last top, on average", delta_color="off", delta_arrow="off")
    c.metric("Days below an earlier top", f"{found['below_top_pct']:.0f}%", "of all days", delta_color="off", delta_arrow="off")
    st.dataframe(pd.DataFrame([{"top on": f"{f['top']:%d %b %Y}" if f["top"] else "the first day", "lowest on": f"{f['lowest']:%d %b %Y}", "fell by": f"{f['depth_pct']:.1f}%", "in rupees": f"₹{f['depth_pct'] / 100 * total:,.0f}",
                                "days down": f["sessions_down"], "back at the top": f"{f['back']:%d %b %Y}" if f["back"] else "not yet", "days until back": str(f["sessions_to_back"] or "open"), "most of it from": f["stock"]} for f in found["falls"]]), hide_index=True, width="stretch")
    st.caption("What today's holdings would have gone through in these days, counted in trading days. The rupees are for today's amounts. A longer history or a harder time can bring a deeper fall: the past ones are no limit.")


def _extras(closes: dict, rets: pd.DataFrame, held: dict, horizon: int, max_loss: float, view: tuple | None) -> None:
    """Stress, forward range and alternative weights under the main portfolio numbers. Each part fails on its own, with the reason shown."""
    st.subheader("If the market falls")
    try:
        gone = lab.missing_sectors(list(rets.columns), {s: holdable[s]["industry"] for s in rets.columns})
        if gone:
            raise ValueError("no industry on file for " + ", ".join(gone))
        market = pd.to_numeric(_bars(NIFTY_KEY, today, token)["Close"], errors="coerce").dropna()
        table = lab.stress_table(lab.betas({s: closes[s] for s in rets.columns}, market), {s: holdable[s]["industry"] for s in rets.columns}, held, max_loss, page_stocks.FUNDS)
    except guard.ScanWindowOpen:
        st.info("The live scan started, so NIFTY was not read and the stress table is not shown.")
    except ValueError as exc:
        st.info(f"The stress table is not shown: {exc}.")
    except Exception as exc:
        st.info(f"The stress table is not shown: NIFTY could not be read ({type(exc).__name__}).")
    else:
        hit = int(table["above_limit"].sum())
        if hit:
            st.warning(f"{hit} of {len(table)} scenarios lose more than your {max_loss:g}% limit.")
        st.dataframe(table.round({"change_pct": 1, "change_inr": 0}), hide_index=True, width="stretch")
        st.caption("Round-number assumptions, not forecasts: each stock moves by its own beta to NIFTY 50 over this history. A fund (gold, silver, bonds, NIFTY, US) moves only as far as it went with NIFTY before: a crash of sectors or a gap of one company does not hit it, but gold and bonds can fall for reasons of their own. Option losses are not linear and are not covered.")
    _factors(rets, held)
    st.subheader(f"Range over the next {horizon} sessions")
    ahead = lab.forward_range(lab.book_returns(rets, held), horizon)
    if ahead["status"] != "OK":
        st.info(f"No range: {ahead['status'].replace('_', ' ').lower()} (at least 120 common sessions are needed).")
    else:
        a1, a2, a3, a4 = st.columns(4)
        a1.metric("Bad case (1 in 20)", f"{ahead['terminal']['0.05'] * 100:+.1f}%")
        a2.metric("Middle", f"{ahead['terminal']['0.5'] * 100:+.1f}%")
        a3.metric("Good case (1 in 20)", f"{ahead['terminal']['0.95'] * 100:+.1f}%")
        a4.metric("Chance of a loss", f"{ahead['probability_of_loss']:.0%}")
        st.caption(f"{ahead['paths']:,} paths that reshuffle blocks of this book's own past days. It knows nothing about events that are not in that history and does not forecast.")
    if rets.shape[1] > 1:
        st.subheader("Same stocks, other weights (%)")
        try:
            weights, vols, notes = lab.weight_ideas(rets, held, view if view and view[0] in rets.columns else None)
        except ValueError as exc:
            st.info(f"Other weights are not shown: {exc}.")
        else:
            st.dataframe(weights.round(1), width="stretch")
            st.caption("Yearly volatility: " + "; ".join(f"{k} {v:.1f}%" for k, v in vols.items()) + f". No stock above {lab.weight_cap(rets.shape[1]):.0%}. Weights that only steady the ride; they say nothing about return, except 'With your view', which leans on the opinion you typed."
                       + (" " + "; ".join(notes) + "." if notes else ""))
            risk_tabs.frontier(rets, held)


def _journal() -> tuple:
    """The journal and the owner's id; an error when there is no database or no owner."""
    return equity_positions.PositionRepository(_repository(_secret("DATABASE_URL"))), equity_positions.owner_of(st.secrets.get("positions", {}).get("owner_key"))


@st.cache_data(ttl=60, show_spinner=False)
def _practice_trades(identity: str) -> list:
    """The owner's practice trades, kept a minute; a failure raises."""
    book, owner = _journal()
    return book.practice(owner)


def _record() -> tuple[int, int]:
    """(won, ended) of the practice trades; (0, 0) without a database."""
    if not has_database:
        return 0, 0
    found = practice.summary(_practice_trades(identity))
    return found["won"], found["trades"]


def _take_held() -> None:
    """Button: put the shares of My positions into the portfolio, at what they cost."""
    say = lambda text: st.session_state.__setitem__("book_said", text)
    try:
        book, owner = _journal()
        held = {str(p["ticker"]): float(p["entry_price"]) * int(p["quantity"]) for p in book.list_open(owner)}
    except Exception as exc:
        LOGGER.warning("positions not read (%s)", type(exc).__name__)
        return say(f"Your positions could not be read ({type(exc).__name__}).")
    known = [s for s in held if s in holdable_names][:MAX_STOCKS]
    if not held:
        return say("No position is recorded. Record your shares under Settings, My positions (page Options, futures, screener).")
    for s in known:
        st.session_state[f"value_{s}"] = round(max(held[s], 1.0), 2)
    st.session_state["book_picks"] = known
    left = [s for s in held if s not in known]
    return say("Taken at the price you paid; change the values if you like." + (f" Left out: {', '.join(left)}." if left else ""))


members = page_stocks.members(_secret("DATABASE_URL"))
has_database = _secret("DATABASE_URL").startswith(("postgresql://", "postgres://"))
identity = hashlib.sha256(_secret("DATABASE_URL").encode("utf-8")).hexdigest()[:16]
token = _secret("UPSTOX_ANALYTICS_TOKEN", "UPSTOX_TOKEN")
now = dt.datetime.now(IST)
today = now.date().isoformat()
names = {s: f"{s}: {row['name']}" for s, row in sorted(members.items())}
holdable = {**members, **page_stocks.FUNDS}          # what can stand in a portfolio
holdable_names = {**{s: f"{row['name']}: {s}" for s, row in page_stocks.FUNDS.items()}, **names}

st.title("Risk management (calculators)")
st.caption("Arithmetic on the numbers you enter and on the closes you choose to read. No orders, no account access, no signal. Limits such as 1% risk or 6% heat are common conventions, not validated rules.")
sizing, limits, streaks, openrisk, portfolio, protect, exits, options, together, luck = st.tabs(["Position size", "Stop for today", "Losing streaks", "Open risk", "Portfolio risk", "Protect shares", "Exit rules", "Option strategy", "All options", "Backtest check"])

mine = my_settings.current(st.session_state, _stored_choices)

with sizing:
    loss_limit.line(st, _secret("DATABASE_URL"), token, now, mine, quiet=True)
    st.caption("The first three figures come from Settings (page Options, futures, screener). A change here is for this sum only.")
    c1, c2, c3 = st.columns(3)
    capital = c1.number_input("Capital (INR)", min_value=1.0, value=max(1.0, mine["sb_investment_capital"]), step=50_000.0, key="size_capital")
    risk_pct = c2.number_input("Risk per trade (% of capital)", min_value=0.01, max_value=100.0, value=mine["sb_max_risk_pct"], step=0.25, key="size_risk")
    cap_pct = c3.number_input("Largest position (% of capital)", min_value=0.1, max_value=100.0, value=mine["sb_max_position_pct"], step=1.0, key="size_cap")
    app_menu.arrive(st, "size_symbol", list(names))
    if st.session_state.get("size_symbol") and "size_entry" not in st.session_state:          # sent here from the stock's own page, without a plan of its own
        _take_price()
    chosen = st.selectbox("Stock (its last price is filled in)", list(names), index=None, format_func=names.get, placeholder="Type a name, for example Tata Steel", key="size_symbol", on_change=_take_price)
    if said := st.session_state.get("size_taken"):
        st.caption(said)
    d1, d2, d3, d4 = st.columns(4)
    direction = d1.radio("Direction", ["long", "short"], horizontal=True, key="size_dir", on_change=lambda: st.session_state.pop("size_stop", None))
    st.session_state.setdefault("size_entry", 100.0)          # not `value=`: the helper hands over an entry and a stop
    entry = d2.number_input("Entry price", min_value=0.01, step=1.0, key="size_entry")
    reward = d3.number_input("Target = this many times the risk", min_value=0.1, value=2.0, step=0.25, key="size_reward")
    lot = d4.number_input("Lot size (1 for cash equity)", min_value=1, value=1, step=1, key="size_lot")
    e1, e2, e3 = st.columns(3)
    kind = e1.selectbox("Charges of", costs.kinds(direction), key=f"size_kind_{direction}", help="Taxes, exchange, GST, broker and demat charge for buying and selling, taken into the number of shares.")
    if kind == costs.OWN:
        cost, slip = e2.number_input("Cost per unit on top of the stop distance (INR)", min_value=0.0, value=0.0, step=0.1, key="size_cost"), 0.0
    else:
        st.session_state.setdefault("size_slip", 0.05)          # not `value=`: the button below may write this field
        cost, slip = 0.0, e2.number_input("Slippage (% a side, at least one price step)", min_value=0.0, max_value=5.0, step=0.05, key="size_slip", help="How much worse than planned you buy and sell. Small stocks and the first minutes cost more.")
    gap = e3.number_input("Gap allowance (% added to the stop distance)", min_value=0.0, value=0.0, step=0.5, key="size_gap")
    mode = st.radio("Stop", ["Type it", "ATR from daily bars"], horizontal=True, key="size_mode")
    stop = None
    if mode == "Type it":
        st.session_state.setdefault("size_stop", 95.0 if direction == "long" else 105.0)
        stop = st.number_input("Stop price", min_value=0.01, step=1.0, key="size_stop")
    else:
        symbol = st.selectbox("Stock for the ATR", list(names), format_func=names.get, key="atr_symbol")
        multiple = st.number_input("ATR multiple", min_value=0.1, value=1.5, step=0.25, key="atr_multiple")
        if st.button("Read daily bars and set the stop") and _ready(token, now):
            try:
                bars = _bars("NSE_EQ|" + members[symbol]["isin"], today, token)
                found = rv.atr_stop(bars, float(entry), direction, float(multiple))
                st.session_state["atr_stop"] = (symbol, float(entry), direction, float(multiple), found["atr"], found["stop"], pd.Timestamp(bars.index[-1]).date().isoformat())
            except guard.ScanWindowOpen:
                st.info(guard.SAID)
            except PermissionError:
                st.error("Upstox rejected the server's token: prices are unavailable until it is renewed.")
            except ValueError as exc:
                st.error(str(exc))
            except Exception as exc:
                st.error(f"Daily bars could not be read for {symbol} ({guard.reason(exc)}).")
        held = st.session_state.get("atr_stop")
        if held and held[:4] == (symbol, float(entry), direction, float(multiple)):
            stop = held[5]
            st.caption(f"ATR 14 = {held[4]:.2f} from bars to {held[6]}, so the stop is {stop:.2f}.")
            if (dt.date.fromisoformat(today) - dt.date.fromisoformat(held[6])).days > STALE_DAYS:
                st.warning(f"The last bar is from {held[6]}: the stock may be suspended, so this ATR and stop are stale.")
        else:
            st.info("Read the bars to set the stop (it resets when the stock, entry, direction or ATR multiple changes).")
    if stop is not None:
        try:
            size = lambda c: rv.size_trade(capital, risk_pct, cap_pct, float(entry), float(stop), float(reward), direction, float(c), float(gap), int(lot))
            r, cost = (size(cost), cost) if kind == costs.OWN else costs.sized(size, kind, direction, float(entry), float(stop), int(lot), float(slip))
        except ValueError as exc:
            st.error(str(exc))
        else:
            if r["ok"]:
                st.success(f"Size the trade at {r['qty']:,} {'lots' if lot > 1 else 'shares'}: inside the risk budget and the position limit.")
            else:
                st.warning(r["message"])
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Lots" if lot > 1 else "Shares", f"{r['qty']:,}", f"limited by the {r['binding']}", delta_color="off")
            m2.metric("Rupees at risk", f"{r['rupees_at_risk']:,.0f}", f"{r['risk_pct_of_capital']:.2f}% of capital", delta_color="off")
            m3.metric("Position value", f"{r['position_value']:,.0f}", f"{r['position_pct_of_capital']:.1f}% of capital", delta_color="off")
            m4.metric("Target", f"{r['target']:,.2f}", f"reward : risk {r['risk_reward']:.2f}", delta_color="off")
            st.caption(f"With a {r['risk_reward']:.1f} reward-to-risk, a strategy breaks even at a {r['breakeven_win_rate_pct']:.0f}% win rate before costs. Quantity is the smaller of what the risk budget and the position limit allow.")
            _charges(r, kind, direction, float(entry), int(lot), float(slip))
            st.markdown("**Is the stop outside the stock's ordinary moves?**")
            against = symbol if mode != "Type it" else chosen
            if not against:
                st.caption("Choose the stock at the top to see how often such a stop is hit, and what its order book costs.")
            if against:
                if kind in costs.KINDS_OF_SHARES and r["qty"]:
                    st.button("Measure the slippage in the order book now", on_click=_measure, args=(against, "NSE_EQ|" + members[against]["isin"], float(entry), r["qty"] * int(lot)), key="size_measure")
                    measured = st.session_state.get("size_book")
                    if measured and measured[0] == against:          # fewer shares than measured pay no more; more of them, or another price, need a new look
                        fits = measured[1] == float(entry) and r["qty"] * int(lot) <= measured[2] * 1.1
                        st.caption(measured[3] if fits else "The entry price or the number of shares has changed since the order book was measured: measure again.")
                _beside_range(against, float(entry), float(stop), r["target"])
                _play(against, float(entry), float(stop), float(r["target"]), r["qty"] * int(lot), kind, float(slip), float(cost))

with limits:
    loss_limit.show(_secret("DATABASE_URL"), token, now, mine)

with streaks:
    risk_tabs.streaks(mine["sb_investment_capital"], mine["sb_max_risk_pct"], _record)

with openrisk:
    st.write("List the open trades: the rupees each puts at risk are the distance to its stop times the quantity.")
    heat_capital = st.number_input("Capital (INR)", min_value=1.0, value=max(1.0, mine["sb_investment_capital"]), step=50_000.0, key="heat_capital")
    blank = pd.DataFrame({"symbol": pd.Series(dtype="object"), "entry": pd.Series(dtype="float64"), "stop": pd.Series(dtype="float64"), "qty": pd.Series(dtype="float64")})
    book = st.data_editor(blank, num_rows="dynamic", width="stretch", key="heat_book")
    if book.empty:
        st.info("Add a row for each open trade.")
    else:
        try:
            h = rv.heat(book, float(heat_capital))
        except ValueError as exc:
            st.error(str(exc))
        else:
            k1, k2, k3 = st.columns(3)
            k1.metric("Rupees at risk", f"{h['total_at_risk']:,.0f}")
            k2.metric("Heat (% of capital)", f"{h['heat_pct']:.2f}%")
            k3.metric("Capital in positions", f"{h['value_pct_of_capital']:.0f}%")
            if h["above_rule_of_thumb"]:
                st.warning(f"Open risk is above {rv.HEAT_RULE_OF_THUMB:.0f}% of capital, the ceiling many risk guides use (a convention, not a validated limit).")
            st.dataframe(h["table"].round(0), hide_index=True, width="stretch")

with portfolio:
    st.write(f"Pick 1 to {MAX_STOCKS} stocks and what you hold in each (INR). Daily closes are read from Upstox when you press the button, and the portfolio is treated as long-only with these weights held fixed.")
    st.button("Take the shares I hold (My positions)", on_click=_take_held, key="book_mine")
    if said := st.session_state.pop("book_said", None):
        st.info(said)
    picks = st.multiselect("Stocks", list(holdable_names), key="book_picks", format_func=holdable_names.get, max_selections=MAX_STOCKS, help="Gold, silver, government bonds, a NIFTY fund and a US fund are in the list too: see what they do to the falls and to the weights.")
    x1, x2 = st.columns(2)
    horizon = int(x1.number_input("Look ahead (sessions)", min_value=5, max_value=250, value=20, step=5, key="mc_horizon"))
    max_loss = float(x2.number_input("Loss you could accept in a bad market (% of the book)", min_value=1.0, max_value=100.0, value=10.0, step=1.0, key="stress_limit"))
    view = None
    if len(picks) > 1 and st.checkbox("Add my own view on one stock to the weights (optional)", key="view_on"):
        w1, w2, w3 = st.columns(3)
        view = (w1.selectbox("Stock", picks, key="view_stock"), float(w2.number_input("I expect this return in a year (%)", min_value=-90.0, max_value=300.0, value=15.0, step=1.0, key="view_return")),
                float(w3.number_input("How sure am I (%)", min_value=5.0, max_value=95.0, value=30.0, step=5.0, key="view_sure")))
    for s in picks:
        st.session_state.setdefault(f"value_{s}", 100_000.0)          # not `value=`: the button above writes these fields
    amounts = {s: st.number_input(f"Value held in {s} (INR)", min_value=1.0, step=10_000.0, key=f"value_{s}") for s in picks}
    if picks and st.button(f"Read daily closes for {len(picks)} stock(s) and compute") and _ready(token, now):
        closes, frames, failed, denied, stopped = {}, {}, [], False, False
        st.session_state.pop("book_read", None)
        for s in picks:
            try:
                frame = _bars("NSE_EQ|" + holdable[s]["isin"], today, token)          # the scan guard runs inside, before every attempt
                series = pd.to_numeric(frame["Close"], errors="coerce").dropna()
                if series.empty:
                    failed.append(f"{s} (no closes returned)")
                else:
                    closes[s], frames[s] = series, frame
            except guard.ScanWindowOpen:
                stopped = True
                break
            except PermissionError:
                denied = True
                break
            except Exception as exc:
                failed.append(f"{s} ({type(exc).__name__})")
        if denied:
            st.error("Upstox rejected the server's token: prices are unavailable until it is renewed.")
        elif stopped:
            st.info("The live scan started while prices were being read, so the read was stopped and nothing was computed. Try again after it ends.")
        elif closes:
            st.session_state["book_read"] = {"closes": closes, "frames": frames, "amounts": dict(amounts), "failed": failed, "day": today}
        else:
            st.warning("Left out because their closes could not be read: " + ", ".join(failed) + ".")
            st.error("There are no closes to work with, so nothing was computed.")
    read = st.session_state.get("book_read")
    if read and (read["amounts"] != amounts or read["day"] != today):          # the shares or the day have changed: figures of another portfolio are never shown
        read = st.session_state.pop("book_read") and None
    if read:
        closes, failed = read["closes"], read["failed"]
        if failed:
            st.warning("Left out because their closes could not be read: " + ", ".join(failed) + ".")
        old = [s for s, c in closes.items() if (dt.date.fromisoformat(today) - pd.Timestamp(c.index[-1]).date()).days > STALE_DAYS] if closes else []
        if old:
            st.warning("Stale last bar (may be suspended): " + ", ".join(old) + ".")
        try:
            rets = rv.returns_frame(closes)
            out = rv.portfolio_risk(rets, {s: amounts[s] for s in rets.columns})
        except ValueError as exc:
            st.error(str(exc))
        else:
            st.caption(f"{out['sessions']} common sessions to {rets.index[-1].date()}.")
            (p1, p2), (p3, p4) = st.columns(2), st.columns(2)  # four in a row cut the paired figures off
            p1.metric("Volatility (annual)", f"{out['vol_annual_pct']:.1f}%")
            p2.metric("1-day VaR 95 / 99", f"{out['var95_pct']:.2f}% / {out['var99_pct']:.2f}%")
            p3.metric("1-day shortfall 95 / 99", f"{out['es95_pct']:.2f}% / {out['es99_pct']:.2f}%")
            p4.metric("Max drawdown (now)", f"{out['max_drawdown_pct']:.1f}% ({out['current_drawdown_pct']:.1f}%)")
            st.dataframe(pd.DataFrame({"weight_pct": out["weights"], "stock_vol_annual_pct": out["stock_vol_annual_pct"], "variance_share_pct": out["variance_share_pct"]}).round(1), width="stretch")
            st.caption(f"Diversification ratio {out['diversification_ratio']:.2f} (1 = no benefit from holding several). VaR is the loss the worst 5% (or 1%) of the stored days equalled or exceeded; "
                       "shortfall is the average of those days. They come from this history only and say nothing about a day worse than any in it.")
            pairs = rv.correlation_pairs(out["correlation"])
            if pairs:
                st.warning("Highly correlated pairs (0.8 or more): " + "; ".join(f"{a}-{b} {c:.2f}" for a, b, c in pairs) + ".")
            st.dataframe(out["correlation"].round(2), width="stretch")
            risk_tabs.model_and_check(rets, {s: amounts[s] for s in rets.columns})
            _falls(rv.worst_falls(rets, {s: amounts[s] for s in rets.columns}), sum(amounts[s] for s in rets.columns))
            _extras(closes, rets, {s: amounts[s] for s in rets.columns}, horizon, max_loss, view)
            risk_tabs.selling(read["frames"], {s: amounts[s] for s in rets.columns})

with protect:
    risk_tabs.protect(read, lambda: pd.to_numeric(_bars(NIFTY_KEY, today, token)["Close"], errors="coerce").dropna(), token, now)

with exits:
    st.write("Pick a past day and see how the same trade would have ended under different exit rules. The trade starts at that day's close.")
    trade = st.radio("Trade", ["Buy the stock", "Short the stock", "Option"], horizontal=True, key="exit_trade")
    option = trade == "Option"
    low_stop = st.radio("First stop", ["ATRs from the entry", f"Just past the {lab.LOW_DAYS}-day low (high for a short)"], horizontal=True, key="exit_stop_kind") != "ATRs from the entry"
    f1, f2, f3 = st.columns(3)
    chosen = f1.selectbox("Stock", list(names), format_func=names.get, key="exit_symbol")
    entry_day = f2.date_input("Entered on", value=now.date() - dt.timedelta(days=60), min_value=now.date() - dt.timedelta(days=HISTORY_DAYS - 60), max_value=now.date(), key="exit_day")
    first_stop = f3.number_input("First stop (ATRs from the entry)", min_value=0.25, max_value=10.0, value=2.0, step=0.25, key="exit_atr", disabled=low_stop)
    if option:
        h1, h2, h3, h4 = st.columns(4)
        kind = h1.selectbox("Option", ["Buy a call", "Buy a put", "Sell a call", "Sell a put"], key="exit_option")
        strike = h2.number_input("Strike (0 = the entry price)", min_value=0.0, value=0.0, step=5.0, key="exit_strike")
        days = int(h3.number_input("Days from entry to expiry", min_value=1, max_value=365, value=30, step=1, key="exit_days"))
        vol_then = h4.number_input("Implied volatility then (%)", min_value=1.0, max_value=300.0, value=25.0, step=1.0, key="exit_vol")
    g1, g2, g3 = st.columns(3)
    band = g1.selectbox("Circuit band", [None, 2, 5, 10, 20], format_func=lambda b: "None (F&O stock) or not known" if b is None else f"{b}%", key="exit_band", disabled=option)
    trip_cost = g2.number_input(f"Round-trip cost (% of the {'premium' if option else 'entry'})", min_value=0.0, max_value=20.0 if option else 5.0, value=3.0 if option else 0.3, step=0.05, key="exit_option_cost" if option else "exit_cost")
    flat_bars = int(g3.number_input("Time stop (sessions without progress)", min_value=1, max_value=100, value=10, step=1, key="exit_time"))
    if st.button("Replay the trade") and _ready(token, now):
        try:
            history, multiple = _bars("NSE_EQ|" + members[chosen]["isin"], today, token), None if low_stop else float(first_stop)
            if option:
                replay = lab.option_replay(history, entry_day, multiple, kind="CE" if kind.endswith("call") else "PE", sold=kind.startswith("Sell"), strike=float(strike) or None, days=days, volatility_pct=float(vol_then),
                                           cost_pct=float(trip_cost), time_stop_bars=flat_bars)
            else:
                replay = lab.exit_replay(history, entry_day, multiple, short=trade == "Short the stock", band_pct=band, cost_pct=float(trip_cost), time_stop_bars=flat_bars, announced=(told := _results_days(chosen))[0])
        except guard.ScanWindowOpen:
            st.info(guard.SAID)
        except PermissionError:
            st.error("Upstox rejected the server's token: prices are unavailable until it is renewed.")
        except ValueError as exc:
            st.error(str(exc))
        except Exception as exc:
            st.error(f"Daily bars could not be read for {chosen} ({guard.reason(exc)}).")
        else:
            opened = f"{replay['entry']:,.2f} on {replay['entry_date']}, first stop {replay['stop']:,.2f}"
            if option:
                st.write(f"{chosen} at {opened} (share price). {kind}, strike {replay['strike']:,.2f}, estimated premium {replay['premium']:,.2f}, last day {replay['settles']}.")
                st.dataframe(replay["table"].round(2), hide_index=True, width="stretch")
                st.caption("Stops and targets follow the share price, not the premium. Every option price here is an ESTIMATE from one typed volatility, not a price that traded: real spreads, strikes and volatility differ. "
                           f"Results are in % of the premium after your cost; the second column shows the same trade if volatility had moved {lab.VOLATILITY_SHOCK:.0%} of its level against you."
                           + (" A sold option can lose many times its premium and needs margin: see the Option strategy tab." if kind.startswith("Sell") else ""))
            else:
                st.write(f"{'Sold short' if trade == 'Short the stock' else 'Bought'} at {opened}.")
                if replay["entry_fill"] != "OK":
                    st.warning(f"That entry could not have been filled ({replay['entry_fill'].replace('_', ' ').lower()}), so the results below are not real.")
                stuck = replay["table"].loc[~replay["table"]["exit_possible"].isin(["OK", "n/a"]), "rules"].tolist()
                if stuck:
                    st.warning("The exit could not have been made on its day under: " + ", ".join(stuck) + ". The real exit would have been later and probably worse.")
                st.dataframe(replay["table"].round(2), hide_index=True, width="stretch")
                if replay["results"]:
                    st.write("Results came after the close of " + ", ".join(f"{d:%d %b %Y}" for d in replay["results"]) + ". A row that was still open then was held over them; the last two rows show a tighter stop, and getting out, before them.")
                if replay["into_results"]:
                    st.warning("The entry was the last close before results: the first night was already a bet on them.")
                st.caption(told[1])
                if replay["gaps"]:
                    _gap_days(replay["gaps"], "NSE_EQ|" + members[chosen]["isin"], trade == "Short the stock")
                if trade == "Short the stock":
                    st.caption("Shares cannot be held short overnight in the cash market: this stands for selling the stock's future. Share prices are used, so the future's premium over the share and the cost of rolling it are left out.")
            st.caption("R is the distance from the entry to the first stop" + ("" if option else "; results are after the cost you typed") + ". Daily bars only: when a bar touches both the stop and the target, the stop counts. "
                       "One trade proves nothing about a rule; choosing rules from replays like this one is how backtests get overfitted.")

with options:
    st.write("List the legs of one position. The result is before charges and assumes every leg is held to expiry.")
    o1, o2, o3 = st.columns(3)
    spot = float(o1.number_input("Price of the underlying now", min_value=0.05, value=100.0, step=1.0, key="opt_spot"))
    days_left = float(o2.number_input("Days to expiry", min_value=1, max_value=1000, value=15, step=1, key="opt_days"))
    vol = float(o3.number_input("Implied volatility (%)", min_value=1.0, max_value=300.0, value=15.0, step=0.5, key="opt_vol"))
    first_legs = pd.DataFrame({"kind": ["CE", "CE"], "side": ["BUY", "SELL"], "strike": [100.0, 105.0], "premium": [3.0, 1.0], "units": [100.0, 100.0]})
    typed = st.data_editor(first_legs, num_rows="dynamic", width="stretch", key="opt_legs", column_config={
        "kind": st.column_config.SelectboxColumn("Type", options=list(strategy.KINDS)), "side": st.column_config.SelectboxColumn("Side", options=["BUY", "SELL"]),
        "strike": st.column_config.NumberColumn("Strike (for FUT: traded price)"), "premium": st.column_config.NumberColumn("Premium"), "units": st.column_config.NumberColumn("Units (lots x lot size)")})
    try:
        legs = strategy.clean(typed.to_dict("records"))
        facts, sensitivity = strategy.summary(legs), strategy.greeks(legs, spot, days_left, vol)
    except ValueError as exc:
        st.error(f"The position could not be worked out: {exc}.")
    else:
        q1, q2, q3, q4 = st.columns(4)
        q1.metric("Premium paid" if facts["net_premium"] >= 0 else "Premium received", f"{abs(facts['net_premium']):,.0f}")
        q2.metric("Most it can make", "no limit" if facts["max_profit"] is None else f"{facts['max_profit']:,.0f}")
        q3.metric("Most it can lose", "no limit" if facts["max_loss"] is None else f"{facts['max_loss']:,.0f}")
        q4.metric("Breaks even at", ", ".join(f"{b:,.2f}" for b in facts["breakevens"]) or "nowhere")
        if facts["max_loss"] is None:
            st.warning("This position can lose without limit if the price rises.")
        st.line_chart(pd.DataFrame(strategy.curve(legs, spot), columns=["price at expiry", "profit"]).set_index("price at expiry"))
        st.dataframe(pd.DataFrame([{"moves like this many units": sensitivity["delta"], "change in that per rupee": sensitivity["gamma"], "rupees per volatility point": sensitivity["vega"], "rupees per day of waiting": sensitivity["theta"]}]).round(2),
                     hide_index=True, width="stretch")
        st.caption("One volatility is used for every leg, though real strikes trade at different ones. "
                   "Stock options and futures held to expiry are settled in shares, so an in-the-money leg can need the full value of the shares, or the shares themselves.")
        st.markdown("**If it opens far away tomorrow**")
        jumped = pd.DataFrame(strategy.jumps(legs, spot, days_left, vol))
        st.dataframe(jumped, hide_index=True, width="stretch", column_config={"opens %": st.column_config.NumberColumn("it opens (%)", format="%+.0f"), "price": st.column_config.NumberColumn("at", format="localized"), "result": st.column_config.NumberColumn("gain or loss against now (₹)", format="localized", step=1)})
        if jumped["result"].min() < 0 and (facts["max_loss"] is None or facts["net_premium"] <= 0):          # with premium paid the loss ends there and stands above
            low = jumped.loc[jumped["result"].idxmin()]
            st.warning(f"The worst of these: {low['opens %']:+.0f}% overnight costs about ₹{-low['result']:,.0f}. A stop cannot help: the first price of the day is already there.")
        st.caption("After results or bad news a share can open like this. The volatility is left as it is: after a jump it usually rises, so a sold option often loses more than shown here.")
        if st.checkbox("Estimate the margin", key="opt_margin"):
            _margin(legs, spot, days_left, vol)

with together:
    risk_tabs.all_options(_repository(_secret("DATABASE_URL")) if has_database else None, identity, token, now, mine["sb_investment_capital"], members, lambda: _practice_trades(identity))

with luck:
    st.write("Upload the daily returns of every rule you tried (one column per rule, one row per day). This asks whether the best one is better than luck.")
    tried = int(st.number_input("Rules tried in total, including ones not in the file", min_value=2, max_value=100_000, value=2, step=1, key="luck_tried"))
    taxed = float(st.number_input("Income tax (% of a year's gain)", min_value=0.0, max_value=60.0, value=costs.SHORT_GAIN, step=1.0, key="luck_tax", help="20.8% for shares sold within 12 months; your own slab for same day, futures and options."))
    sheet = st.file_uploader("Daily returns (CSV)", type=["csv"], key="luck_file")
    if sheet:
        try:
            if sheet.size > MAX_BYTES:
                raise ValueError("the file is over 5 MB")
            verdict = _verdict(sheet.getvalue(), tried, taxed)
        except ValueError as exc:
            st.error(f"The file could not be checked: {exc}.")
        else:
            v1, v2, v3 = st.columns(3)
            v1.metric(f"Best rule: {verdict['best']}", f"Sharpe {verdict['sharpe_annual']:.2f}", f"{verdict['days']} days", delta_color="off")
            v2.metric("Chance it beats luck", f"{verdict['dsr']:.0%}", f"after {verdict['trials']} tries", delta_color="off")
            v3.metric("Chance the pick was overfitted", f"{verdict['pbo']:.0%}")
            y1, y2, y3 = st.columns(3)
            y1.metric("Return a year", f"{verdict['gross']:+.1f}%", "before income tax", delta_color="off")
            y2.metric("Return a year after tax", f"{verdict['net']:+.1f}%", f"tax {taxed:g}% of each year's gain", delta_color="off")
            y3.metric("Biggest fall", f"{verdict['worst']:.1f}%", "from a top to the next bottom", delta_color="off")
            if verdict["too_little"]:
                st.warning("Too little data: " + "; ".join(verdict["too_little"]) + ". Even a good result here can be chance.")
            if verdict["passes"]:
                st.success("The best rule clears both checks on this data. That is a reason to test it forward, not proof that it works.")
            else:
                st.warning("The best rule is not clearly better than luck: it needs at least 95% on the first check and under 50% on the second.")
            st.caption("Deflated Sharpe ratio and probability of backtest overfitting. The file is read in memory and not stored. Costs must already be inside the returns.")
