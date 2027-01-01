"""What the newer parts of the Risk calculators show: losing streaks, protecting shares with NIFTY, all option positions together, whether VaR was right, and the time to sell. The arithmetic is in `risk_more`; nothing here sends an order or says what to buy."""
from __future__ import annotations

import datetime as dt
import logging
import math
from collections.abc import Callable, Mapping
from typing import Any

import pandas as pd
import streamlit as st

import hedge_prices
import intraday_view as live
import page_charts
import portfolio_opt
import risk_lab as lab
import risk_more as more
import scan_guard as guard
from risk_view import returns_frame

LOGGER = logging.getLogger("risk_tabs")
INDEX_KEYS = {"NIFTY": "NSE_INDEX|Nifty 50", "BANKNIFTY": "NSE_INDEX|Nifty Bank", "FINNIFTY": "NSE_INDEX|Nifty Fin Service", "MIDCPNIFTY": "NSE_INDEX|NIFTY MID SELECT", "NIFTYNXT50": "NSE_INDEX|Nifty Next 50"}
CHAIN_SQL = """SELECT symbol, trade_date, (detail->>'spot')::float8 AS spot, (detail->>'atm_iv')::float8 AS iv FROM quant_app.exchange_daily_facts
WHERE kind = 'fo_chain' AND trade_date = (SELECT max(trade_date) FROM quant_app.exchange_daily_facts WHERE kind = 'fo_chain' AND trade_date >= %s) AND detail ? 'spot'"""
WHOLE = st.column_config.NumberColumn(format="localized")
KIND_NAMES = {"Call (CE)": "CE", "Put (PE)": "PE", "Future": "FUT"}
SIDES = {"bought": "BUY", "sold": "SELL"}
EMPTY = {"underlying": "object", "what": "object", "I have": "object", "strike": "float64", "price paid or got": "float64", "units": "float64", "expiry": "datetime64[ns]", "price now": "float64"}


def rupees(amount: float | None) -> str:
    """₹1,250, or the words for a loss without an end."""
    return "no limit" if amount is None else f"{'-' if round(amount) < 0 else ''}₹{abs(round(amount)):,}"


@st.cache_data(ttl=3600, show_spinner=False, max_entries=50)
def _paths(win: float, reward: float, risk: float, cost: float, trades: int) -> dict[str, Any]:
    """The simulated accounts, kept: every other field of the page would work them out again."""
    return more.account_paths(win, reward, risk, cost, trades)


def streaks(capital: float, risk_pct: float, record: Callable[[], tuple[int, int]]) -> None:
    """Losing streaks, what they do to the money, and the size a record of trades allows. `record`: (won, ended) of the owner's practice trades."""
    st.write("Even a good method loses several times in a row. This shows how often that happens and what is left of your money then.")
    a, b, c = st.columns(3)
    win = a.number_input("Trades I win (of 100)", min_value=1.0, max_value=99.0, value=40.0, step=1.0, key="luck_win")
    reward = b.number_input("A win brings this many times the risk", min_value=0.1, max_value=20.0, value=2.0, step=0.1, key="luck_reward")
    trades = int(c.number_input("Number of trades", min_value=5, max_value=1000, value=50, step=5, key="luck_trades"))
    d, e, f = st.columns(3)
    money = d.number_input("Money (₹)", min_value=1.0, value=max(1.0, capital), step=10_000.0, key="luck_money")
    risk = e.number_input("Risk per trade (%)", min_value=0.1, max_value=50.0, value=risk_pct, step=0.25, key="luck_risk")
    cost = f.number_input("Costs (% of the amount risked)", min_value=0.0, max_value=100.0, value=10.0, step=1.0, key="luck_cost", help="Taxes, charges and slippage of one trade against the rupees at risk. ₹50 of costs on a risk of ₹500 are 10%.") / 100.0
    lose, average = 1.0 - win / 100.0, more.expected(win / 100.0, reward, cost)
    st.markdown(f"In **{trades} trades** a run of **{more.usual_streak(lose, trades)} losses in a row** is normal: it comes as often as not.")
    st.dataframe(more.streak_table(lose, trades, money, risk, cost).round({"chance %": 0, "money left ₹": 0, "gain needed to come back %": 1}), hide_index=True, width="stretch", column_config={"money left ₹": WHOLE})
    paths = _paths(win / 100.0, reward, risk, cost, trades)
    st.dataframe(pd.DataFrame([{"at some time my money is down by": f"{k}% (₹{money * k / 100:,.0f})", "chance": "under 1 in 100" if 0 < v < 0.01 else f"{v:.0%}"} for k, v in paths["falls"].items()]), hide_index=True, width="stretch")
    x, y, z = st.columns(3)
    for place, words, name in ((x, "Bad end (1 in 20)", "bad"), (y, "Middle", "middle")):
        huge = paths[name] >= more.MOST_GAIN * 0.999
        place.metric(words, f"over {more.MOST_GAIN:,.0f}%" if huge else f"{paths[name]:+.0f}%", "check the figures above" if huge else rupees(money * paths[name] / 100), delta_color="off", delta_arrow="off")
    z.metric("Chance to end with a loss", f"{paths['loss']:.0%}")
    if average <= 0:
        st.error(f"With these figures each trade loses {-average:.2f} times the risk on average after costs. No size makes that good: more trades only lose more.")
    else:
        st.caption(f"On average a trade earns {average:.2f} times the risk after costs, if the figures above are true.")
    st.markdown("**How much may I risk, going by my own results?**")
    try:
        won, ended = record()
    except Exception as exc:
        LOGGER.warning("practice record not read (%s)", type(exc).__name__)
        won, ended = 0, 0
        st.caption(f"Your practice trades could not be read ({type(exc).__name__}): type the figures.")
    g, h = st.columns(2)
    ended = int(g.number_input("Trades I have ended", min_value=0, max_value=100_000, value=ended, step=1, key="luck_ended", help="Filled with your practice trades."))
    won = int(h.number_input("of them won after costs", min_value=0, max_value=100_000, value=won, step=1, key="luck_won"))
    if won > ended:
        st.error("More won than ended: check the two figures.")
        return
    found = more.size_from_record(won, ended, reward, cost)
    if not found["enough"]:
        st.info(f"Not worked out: {found['trades']} ended trades. Under {more.ENOUGH} the win rate is mostly luck, and a size built on it is dangerous. Until then keep to 1% or less.")
    elif found["used_pct"] <= 0:
        st.warning(f"**Nothing.** {won} of {ended} won: the true rate may be as low as {found['low']:.0%}, and with that these trades do not earn their costs.")
    else:
        st.success(f"At most **{found['used_pct']:.1f}%** of the money per trade (₹{money * found['used_pct'] / 100:,.0f}). {won} of {ended} won, so the true rate may be as low as {found['low']:.0%}: that low figure is used.")
        st.caption(f"This is the Kelly formula. Its full answer is {found['full_pct']:.1f}%; only a quarter of it is taken, because a win rate that is a little wrong makes the full size ruinous.")
    st.caption("The chance of a run is exact when every trade has the same chance and does not depend on the one before. Real losses often come together, so real runs can be longer. The falls come from 20,000 simulated accounts.")


def _market(repo: Any, today: dt.date) -> dict[str, dict[str, Any]]:
    """{name: {"spot", "iv", "day"}} at the newest stored close; a failure raises."""
    import fo_positioning as fop
    return {r["symbol"]: {"spot": r["spot"], "iv": r["iv"], "day": r["trade_date"]} for r in fop._read(repo, {"r": (CHAIN_SQL, (today - dt.timedelta(days=10),))})["r"] if r["spot"]}


@st.cache_data(ttl=900, show_spinner=False)
def _stored_market(day_iso: str, identity: str, _repo: Any) -> dict[str, dict[str, Any]]:
    """`_market`, kept 15 minutes."""
    return _market(_repo, dt.date.fromisoformat(day_iso))


@st.cache_data(ttl=60, show_spinner=False)
def _last_prices(keys: tuple[tuple[str, str], ...], _token: str) -> dict[str, float]:
    """{name: last price}, kept a minute; a failure raises."""
    guard.note(dt.datetime.now(more.IST))
    found = live.fetch(_token, dict(keys))
    if "error" in found:
        raise LookupError(found["error"])
    return {n: float(q["last_price"]) for n, q in found["quotes"].items() if isinstance(q.get("last_price"), (int, float)) and q["last_price"] > 0}


def practice_rows(trades: list[Mapping[str, Any]], names: Mapping[str, str]) -> pd.DataFrame:
    """The open practice futures and options as rows of the table. `names`: {instrument key: name}; one whose name is not known is left out."""
    words = {v: k for k, v in KIND_NAMES.items()}
    rows = [{"underlying": names[t["behind_key"]], "what": words["FUT" if t["kind"] == "future" else "CE" if t["is_call"] else "PE"], "I have": "bought" if t["bought_first"] else "sold", "strike": float(t["strike"] if t["kind"] == "option" else t["entry"]),
             "price paid or got": float(t["entry"]) if t["kind"] == "option" else math.nan, "units": float(t["units"]), "expiry": pd.Timestamp(t["expiry"]), "price now": math.nan} for t in trades if t["left_at"] is None and t["kind"] != "share" and t["behind_key"] in names]
    return pd.DataFrame(rows, columns=list(EMPTY)).astype(EMPTY)


def unfilled(row: Mapping[str, Any]) -> list[str]:
    """The fields of a row that are still empty, in the words of the table; a future has no premium."""
    needed = {"underlying": "stock or index", "what": "what", "I have": "bought or sold", "strike": "strike / price", "price paid or got": "paid or got", "units": "units", "expiry": "expiry"}
    return [words for field, words in needed.items() if pd.isna(row[field]) and not (field == "price paid or got" and row["what"] == "Future")]


def _add(where: Any, table: pd.DataFrame, choices: list[str], today: dt.date) -> None:
    """Ordinary fields for one position; the button puts it under the rows of the table."""
    with where.expander("Add a position", expanded=table.empty), st.form("book_form", border=False):
        a, b, c = st.columns(3)
        name = a.selectbox("Stock or index", choices, key="book_name")
        what = b.selectbox("What", list(KIND_NAMES), key="book_what")
        have = c.radio("I have", list(SIDES), horizontal=True, key="book_side")
        d, e, f, g = st.columns(4)
        strike = d.number_input("Strike (future: the price I traded at)", min_value=0.0, value=0.0, step=50.0, key="book_strike")
        paid = e.number_input("Premium paid or got (future: 0)", min_value=0.0, value=0.0, step=1.0, key="book_paid")
        units = f.number_input("Units (lots x lot size)", min_value=1, max_value=10_000_000, value=1, step=1, key="book_units")
        expiry = g.date_input("Expiry", value=None, min_value=today, max_value=today + dt.timedelta(days=5 * 366), key="book_expiry")
        pressed = st.form_submit_button("Add it")
        if pressed and (strike <= 0 or expiry is None):
            st.error("Type the strike (for a future the price you traded at) and choose the expiry day.")
        elif pressed and paid <= 0 and what != "Future":
            st.error("Type the premium you paid or got for one unit: with 0 the loss would look too small.")
        elif pressed:
            new = pd.DataFrame([{"underlying": name, "what": what, "I have": have, "strike": float(strike), "price paid or got": math.nan if what == "Future" else float(paid), "units": float(units), "expiry": pd.Timestamp(expiry), "price now": math.nan}], columns=list(EMPTY)).astype(EMPTY)
            st.session_state["book_rows"] = new if table.empty else pd.concat([table.astype(EMPTY), new], ignore_index=True)
            st.session_state["book_turn"] = st.session_state.get("book_turn", 0) + 1
            st.rerun()


def all_options(repo: Any, identity: str, token: str, now: dt.datetime, capital: float, members: Mapping[str, Mapping[str, str]], trades: Callable[[], list[Mapping[str, Any]]]) -> None:
    """Every option and future of the owner in one table, and what a move of everything does to them together."""
    st.write("Put all your open options and futures here, of any stock or index. Each may look small; together they can be one large bet.")
    if repo is None:
        st.info("The research database is not configured on the server, so the stocks and their prices are not known.")
        return
    try:
        market = {n: dict(v) for n, v in _stored_market(now.date().isoformat(), identity, repo).items()}
    except Exception as exc:
        LOGGER.warning("F&O closes not read (%s)", type(exc).__name__)
        st.warning(f"The stored closes could not be read ({type(exc).__name__}).")
        return
    if not market:
        st.info("No F&O close of the last ten days is stored.")
        return
    keys = {**{s: "NSE_EQ|" + m["isin"] for s, m in members.items() if s in market}, **{s: k for s, k in INDEX_KEYS.items() if s in market}}
    if st.button("Take my open practice trades", key="book_take"):
        try:
            taken = practice_rows(trades(), {k: s for s, k in keys.items()})
        except Exception as exc:
            LOGGER.warning("practice trades not read (%s)", type(exc).__name__)
            st.warning(f"Your practice trades could not be read ({type(exc).__name__}).")
        else:
            st.session_state["book_rows"], st.session_state["book_turn"] = taken, st.session_state.get("book_turn", 0) + 1
            if taken.empty:
                st.info("No practice future or option is open.")
    begin = st.session_state.get("book_rows", pd.DataFrame({c: pd.Series(dtype=t) for c, t in EMPTY.items()}))
    choices = sorted(market, key=lambda s: (s not in INDEX_KEYS, s))
    form = st.container()          # above the table, but it adds to what stands in the table
    typed = st.data_editor(begin, num_rows="dynamic", width="stretch", hide_index=True, key=f"book_edit_{st.session_state.get('book_turn', 0)}", column_config={
        "underlying": st.column_config.SelectboxColumn("Stock or index", options=choices), "what": st.column_config.SelectboxColumn("What", options=list(KIND_NAMES)), "I have": st.column_config.SelectboxColumn("I have", options=list(SIDES)),
        "strike": st.column_config.NumberColumn("Strike / price", help="For a future: the price you traded at.", min_value=0.0), "price paid or got": st.column_config.NumberColumn("Paid or got", help="The premium of one unit; empty for a future.", min_value=0.0), "units": st.column_config.NumberColumn("Units", help="Lots x lot size.", min_value=1.0),
        "expiry": st.column_config.DateColumn("Expiry"), "price now": st.column_config.NumberColumn("Price now", help="Optional: what the option trades at now. It gives a better volatility than the stored one.", min_value=0.0)})
    _add(form, typed, choices, now.date())
    rows = [r for r in typed.to_dict("records") if not all(pd.isna(v) for v in r.values())]
    if not rows:
        st.info("Nothing is in the table yet: add each option or future you hold.")
        return
    if missing := [f"row {n}: {', '.join(gone)}" for n, r in enumerate(rows, 1) if (gone := unfilled(r))]:
        st.info("Still to fill in: " + "; ".join(missing) + ".")
        return
    used, said = {r["underlying"] for r in rows if r["underlying"] in keys}, ""
    if token and used and not guard.blocked(now):
        try:
            for name, price in _last_prices(tuple(sorted((n, keys[n]) for n in used)), token).items():
                market[name] |= {"spot": price, "live": True}
        except Exception as exc:
            LOGGER.warning("prices for the option book not read (%s)", type(exc).__name__)
    old = sorted(n for n in {r["underlying"] for r in rows} if n in market and not market[n].get("live"))
    if old:
        said = f" At the close of {market[old[0]]['day']:%d %b %Y}: {', '.join(old)}."
    try:
        found = more.option_book([{**r, "kind": KIND_NAMES.get(r["what"]), "side": SIDES.get(r["I have"]), "premium": r["price paid or got"]} for r in rows], market, now)
    except ValueError as exc:
        st.error(f"Not worked out: {exc}.")
        return
    a, b, c, d = st.columns(4)
    a.metric("If everything falls 1%", rupees(found["total"]["1% down ₹"]))
    b.metric("If everything rises 1%", rupees(found["total"]["1% up ₹"]))
    c.metric("Each day of waiting", rupees(found["total"]["a day of waiting ₹"]))
    d.metric("Volatility up 1 point", rupees(found["total"]["volatility 1 point up ₹"]))
    lost, move, how = found["worst"]
    share = -lost / capital * 100 if capital > 0 else 0.0
    if lost < 0:
        (st.error if share > 10 else st.warning)(f"Worst of the cases below: everything moves {move:+d}%, {how}: **{rupees(lost)}**" + (f", {share:.0f}% of your ₹{capital:,.0f}." if capital > 0 else "."))
    st.markdown("**Most I can lose if all is held to expiry:** " + ("**without limit**: a call or a future is sold without protection." if found["most"] is None else f"{rupees(found['most'])}" + (f", {found['most'] / capital:.1f} times your money." if capital > 0 and found["most"] > capital else ".")))
    st.markdown("**A sudden move of everything together, ₹**")
    st.dataframe(found["grid"].round(0), hide_index=True, width="stretch", column_config={w: WHOLE for w in more.VOL_FACTORS})
    st.markdown("**By stock or index** (most to lose: if held to expiry)")
    shown = found["by_name"].copy()
    shown["most to lose ₹"] = [rupees(None if v is None or pd.isna(v) else v) for v in shown["most to lose ₹"]]
    st.dataframe(shown.round({c: 0 for c in shown.columns[2:6]}), hide_index=True, width="stretch", column_config={c: WHOLE for c in shown.columns[1:6]})
    st.caption("Estimates from the Black-Scholes formula, before charges and without the margin." + said + (f" Volatility of the last stored close is used for {', '.join(found['stored'])}: type the option's price now for a better figure." if found["stored"] else "")
               + " A sudden move is counted from what the positions are worth now, the most to lose at expiry from what you paid or got: so the first can be the larger one. Real stocks do not all move by the same share, and in a crash volatility can rise by far more than a quarter. Stock options and futures held to expiry are settled in shares.")


@st.cache_data(ttl=3600, show_spinner=False)
def _contracts(day_iso: str, _token: str) -> dict[str, Any]:
    """NIFTY's puts, kept an hour; a failure raises."""
    return hedge_prices.read(_token, dt.date.fromisoformat(day_iso), dt.datetime.now(more.IST))


@st.cache_data(ttl=60, show_spinner=False)
def _put_prices(wanted: tuple[tuple[float, str], ...], _token: str) -> tuple[dict[float, tuple[float, bool]], dt.datetime]:
    """The prices of a few puts and when they were read, kept a minute; a failure raises."""
    at = dt.datetime.now(more.IST)
    guard.note(at)
    return hedge_prices.prices(_token, dict(wanted), at), at


def future_month(days: list[dt.date], today: dt.date) -> dt.date:
    """The expiry of the NIFTY future to use: the last expiry of a month, the first that is not about to end. Futures of a month have the lot of its last options."""
    ends = sorted({(d.year, d.month): d for d in sorted(days)}.values())
    return next((d for d in ends if (d - today).days >= 4), ends[-1])


def protect(book: Mapping[str, Any] | None, nifty: Callable[[], pd.Series], token: str, now: dt.datetime) -> None:
    """A hedge of the portfolio computed under Portfolio risk: futures, puts, or simply fewer shares."""
    st.write("How to make a fall of the market hurt less: sell NIFTY futures, buy a NIFTY put, or simply hold fewer shares.")
    if not book:
        st.info("First choose your shares in the tab Portfolio risk and press its button. They are used here.")
        return
    if not token:
        st.warning("The Upstox token is not configured on the server: there are no prices.")
        return
    held = {s: book["amounts"][s] for s in book["closes"]}
    total = sum(held.values())
    try:
        market = nifty()
        betas = lab.betas(book["closes"], market)
        rets = returns_frame({**book["closes"], lab.BENCHMARK: market})
        share_of = more.explained(lab.book_returns(rets[list(held)], held), rets[lab.BENCHMARK])
        listed = _contracts(now.date().isoformat(), token)["puts"]
    except guard.ScanWindowOpen:
        st.info(guard.SAID)
        return
    except ValueError as exc:
        st.info(f"Not worked out: {exc}.")
        return
    except Exception as exc:
        LOGGER.warning("hedge not worked out (%s)", type(exc).__name__)
        st.warning(f"Not worked out: NIFTY or its contracts could not be read ({guard.reason(exc)}).")
        return
    spot, spot_of = float(market.iloc[-1]), f"NIFTY's close of {pd.Timestamp(market.index[-1]):%d %b}, as its price now could not be read"
    try:
        if not guard.blocked(now):
            spot, spot_of = _last_prices((("NIFTY", INDEX_KEYS["NIFTY"]),), token)["NIFTY"], "NIFTY's last price"          # beside puts of this moment yesterday's close would be wrong
    except Exception as exc:
        LOGGER.warning("NIFTY's price now not read (%s)", type(exc).__name__)
    x, y = st.columns(2)
    want = float(x.number_input("How much of the market risk to take away (%)", min_value=10.0, max_value=100.0, value=50.0, step=10.0, key="hedge_share"))
    days = list(listed)
    expiry = y.selectbox("Puts that expire on", days, index=next((n for n, d in enumerate(days) if (d - now.date()).days >= 20), len(days) - 1), format_func=lambda d: f"{d:%d %b %Y}", key="hedge_expiry")
    strikes, month = listed[expiry], future_month(days, now.date())
    lot, put_lot = (next(iter(listed[d].values()))[1] for d in (month, expiry))
    found, puts = (more.hedge(held, betas, spot, size, want) for size in (lot, put_lot))
    like = found["moves_like"]
    if like <= 0:
        st.info("These holdings did not fall with NIFTY in this history: a NIFTY hedge would add risk, not take it away.")
        return
    st.markdown(f"Your ₹{total:,.0f} move like **₹{like:,.0f} of NIFTY**. One lot of the future of {month:%d %b} is {lot} x {spot:,.2f} = **₹{found['lot_worth']:,.0f}**. NIFTY explains **{share_of:.0%}** of your ups and downs; the rest no NIFTY hedge takes away.")
    fewer = total * want / 100.0
    if found["lots"] < 1:
        times = found["lot_worth"] / like
        st.warning((f"**Too small for a hedge.** One lot is {times:,.1f} times as large as what you hold: selling one future, or buying one put, would be a bet on a fall, not a protection. " if times > 1 else
                    f"One lot takes away {times:.0%} of the market risk, more than the {want:.0f}% you asked for: choose {math.ceil(times * 10) * 10}% above to see it. ")
                   + f"What works without a contract: hold ₹{fewer:,.0f} less in these shares. That takes away {want:.0f}% of the market risk.")
    else:
        st.success(f"Futures: sell **{found['lots']}** {'lot' if found['lots'] == 1 else 'lots'} (exactly it would be {found['exact']:.2f}). Or hold ₹{fewer:,.0f} less in these shares, which does the same without margin.")
    st.markdown("**What a put costs**")
    offered = {k: strikes[k][0] for k in hedge_prices.near(strikes, spot)}
    try:
        if guard.blocked(now):
            raise guard.ScanWindowOpen()
        prices, read_at = _put_prices(tuple(offered.items()), token)
    except guard.ScanWindowOpen:
        st.info(guard.SAID)
        prices, read_at = {}, now
    except Exception as exc:
        LOGGER.warning("put prices not read (%s)", type(exc).__name__)
        st.warning(f"The prices of the puts could not be read ({type(exc).__name__}).")
        prices, read_at = {}, now
    lots = max(puts["lots"], 1)
    if prices:
        st.dataframe(pd.DataFrame([{"strike": k, "protects beyond a fall of": f"{max(1 - k / spot, 0) * 100:.1f}%", "price": p, "that is": "a seller's price" if asked else "the last trade", f"cost of {lots} {'lot' if lots == 1 else 'lots'} ₹": p * put_lot * lots, "in % of my shares": 100 * p * put_lot * lots / total} for k, (p, asked) in prices.items()]).round(2), hide_index=True, width="stretch", column_config={"strike": WHOLE})
        st.caption(f"Read at {read_at:%H:%M}. A last trade can be old: nobody may sell at that price now. The whole cost is lost when NIFTY stays above the strike.")
    if found["lots"] >= 1:
        chosen = st.selectbox("Show the put with strike", list(prices), format_func=lambda k: f"{k:,.0f}", key="hedge_strike") if prices and puts["lots"] else None
        table = more.hedge_table(like, spot, lot, found["lots"], (chosen, prices[chosen][0], puts["lots"], put_lot) if chosen else None)
        st.dataframe(table.round(0), hide_index=True, width="stretch", column_config={c: WHOLE for c in table.columns[1:]})
    st.caption(f"Counted from {spot_of}, and from how your shares moved with NIFTY in the past; that can change. Sold futures also take away the gain when NIFTY rises, and need margin and daily payments. The future is counted at NIFTY's own price, before charges. A calculation, not advice.")


@st.cache_data(ttl=3600, show_spinner=False, max_entries=20)
def _models(book: pd.Series) -> tuple[dict[str, float] | None, pd.DataFrame | str]:
    """The volatility expected tomorrow and the judged history of VaR (or why there is none), kept an hour."""
    try:
        checked: pd.DataFrame | str = more.judged(more.rolling_var(book))
    except ValueError as exc:
        checked = str(exc)
    return more.tomorrow(book), checked


def _extremes(book: pd.Series) -> None:
    """Are the extreme days of these shares worse than the usual formulas believe? (Q-Q plot)"""
    st.subheader("Are bad days worse than the formulas think?")
    if (found := more.against_normal(book)) is None:
        st.info("Not shown: at least 120 common days with movement are needed.")
        return
    st.markdown(f"The worst day was **{found['worst']:.1f}%**. A normal curve, which many formulas use, would have put it near {found['worst_normal']:.1f}%. Falls of more than three usual days came **{found['beyond']}** times; the curve expects {found['beyond_normal']:.1f}.")
    page_charts.against_line(st, found["points"])
    st.caption("Each point is one day (a Q-Q plot). On the dashed line the day is as the normal curve expects. Points below the line at the left end are crashes worse than it expects; points above it at the right end are larger jumps up.")


def frontier(rets: pd.DataFrame, held: Mapping[str, float]) -> None:
    """The efficient frontier of the past beside the owner's mix."""
    cap = lab.weight_cap(rets.shape[1])
    found = _frontier(rets, cap)
    st.markdown("**The efficient frontier of the past**")
    if found["status"] != "OK":
        st.info(f"Not shown: {found['status'].replace('_', ' ').lower()}.")
        return
    book = lab.book_returns(rets, held)
    page_charts.frontier(st, found["line"], {"Your mix": (float(book.std(ddof=1)) * math.sqrt(252) * 100, float(book.mean()) * 252 * 100), **found["stocks"]}, "Your mix")
    st.caption(f"The line: for each return the calmest mix of these shares, none above {cap:.0%}. Further left is calmer, further up earned more. It is drawn afterwards, with the returns these days happened to bring: the best mix of the past is rarely the best of the next year, so do not copy weights from it.")


@st.cache_data(ttl=3600, show_spinner=False, max_entries=20)
def _frontier(rets: pd.DataFrame, cap: float) -> dict[str, Any]:
    """`portfolio_opt.frontier`, kept an hour."""
    return portfolio_opt.frontier(rets, cap=cap)


def model_and_check(rets: pd.DataFrame, held: Mapping[str, float]) -> None:
    """Under the portfolio's VaR: what the volatility model expects for tomorrow, and how often past days were worse than such a figure."""
    total = float(sum(held.values()))
    with st.spinner("Checking the figures against the past"):
        ahead, checked = _models(lab.book_returns(rets, held))
    st.subheader("Is it calmer or wilder than usual now?")
    if ahead is None:
        st.info("The volatility model could not be fitted to these prices, so nothing is shown.")
    else:
        a, b, c = st.columns(3)
        a.metric("Expected move tomorrow, up or down", f"{ahead['vol_pct']:.2f}%", f"{more.yearly(ahead['vol_pct']):.0f}% a year", delta_color="off", delta_arrow="off")
        b.metric("Its long-run level", f"{ahead['usual_pct']:.2f}%", "wilder now" if ahead["vol_pct"] > ahead["usual_pct"] * 1.1 else "calmer now" if ahead["vol_pct"] < ahead["usual_pct"] * 0.9 else "about as usual", delta_color="off", delta_arrow="off")
        c.metric("VaR 95 / 99 for tomorrow", f"{ahead['var95_pct']:.2f}% / {ahead['var99_pct']:.2f}%", f"₹{total * ahead['var95_pct'] / 100:,.0f} / ₹{total * ahead['var99_pct'] / 100:,.0f}", delta_color="off", delta_arrow="off")
        st.caption("A GARCH(1,1) model: wild days are followed by wild days. It says how much the shares may move, never which way." + ("" if ahead["checked"] else " Its own checks did not pass for these shares: take it with care."))
    _extremes(lab.book_returns(rets, held))
    st.subheader("Was the VaR figure right in the past?")
    if isinstance(checked, str):
        st.info(f"Not checked: {checked}.")
        return
    st.dataframe(pd.DataFrame({"figure": checked["level"], "made": checked["way"], "days": checked["days"], "days that were worse": checked["worse days"], "there should be about": checked["expected"].round(1), "so the figure was": checked["verdict"]}), hide_index=True, width="stretch")
    if checked["verdict"].str.startswith("too low").any():
        st.warning("At least one of these figures was too low for your shares: real losses went past it more often than they should. Count on more than it says.")
    st.caption(f"Each day is judged by a figure made only from the {more.WINDOW} days before it. A VaR 95 should be passed on 5 of 100 days, a VaR 99 on 1 of 100. The table at the top uses all stored days, so it can differ a little.")


def selling(frames: Mapping[str, pd.DataFrame], held: Mapping[str, float]) -> None:
    """How long it takes to sell each holding without pushing its price."""
    st.subheader("How fast could I sell?")
    share = float(st.number_input("I am at most this part of the trading (%)", min_value=1.0, max_value=50.0, value=10.0, step=1.0, key="sell_share", help="Selling faster than the others buy pushes the price down. 10% is a common convention."))
    rows, missing = [], []
    for name, amount in held.items():
        try:
            found = more.time_to_sell(amount, frames[name], share)
        except ValueError as exc:
            missing.append(f"{name} ({exc})")
            continue
        rows.append({"stock": name, "I hold ₹": amount, "of a normal day's trading": f"{found['of_day_pct']:.2g}%", "on a normal day": more.how_long(found["sessions"]), "on a quiet day": more.how_long(found["quiet_sessions"]), "slow": found["quiet_sessions"] > 1})
    if rows:
        table = pd.DataFrame(rows)
        if slow := table.loc[table["slow"], "stock"].tolist():
            st.warning("More than one day to sell on a quiet day: " + ", ".join(slow) + ". A stop does not protect you there: hold less.")
        st.dataframe(table.drop(columns="slow"), hide_index=True, width="stretch", column_config={"I hold ₹": WHOLE})
    if missing:
        st.caption("Not worked out: " + "; ".join(missing) + ".")
    st.caption("From the trading of the last 20 days. A stock locked at its lower circuit has no buyers at all: then nothing can be sold, however large its usual trading.")
