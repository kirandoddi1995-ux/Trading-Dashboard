"""My practice trades: the owner buys and sells with pretend money at the prices of the live order book (`practice.py`). No order is ever sent."""
import streamlit as st

st.set_page_config(layout="wide", page_title="My practice trades", page_icon=":material/sports_score:")

from deployment_security import require_streamlit_auth  # noqa: E402

require_streamlit_auth(st)

import datetime as dt  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402

import pandas as pd  # noqa: E402

import app_menu  # noqa: E402
import equity_positions as journal  # noqa: E402
import fundamentals_view as fv  # noqa: E402
import intraday_view as live  # noqa: E402
import loss_limit  # noqa: E402
import my_settings  # noqa: E402
import own_rule  # noqa: E402
import page_stocks  # noqa: E402
import practice  # noqa: E402
import practice_review as review  # noqa: E402
from production_repository import ProductionRepository  # noqa: E402

LOGGER = logging.getLogger("my_practice_page")
IST = page_stocks.IST


def _secret(*names: str) -> str:
    """The first configured server-side value among `names` (environment first, then Streamlit secrets); never shown."""
    for name in names:
        try:
            if value := os.environ.get(name) or st.secrets.get(name, ""):
                return str(value)
        except Exception:
            LOGGER.debug("no secrets file")
    return ""


url, token = _secret("DATABASE_URL"), _secret("UPSTOX_ANALYTICS_TOKEN", "UPSTOX_TOKEN")
now = dt.datetime.now(IST)
members = page_stocks.members(url)


def _owner() -> str:
    """The owner's id."""
    return journal.owner_of(st.secrets.get("positions", {}).get("owner_key"))


def _fetch(wanted: dict) -> dict:
    """Quotes with their order books, never kept: a trade is made at the price of this moment."""
    return live.fetch(token, wanted) if token else {"error": "no Upstox token on this server"}


def _close_of(key: str, day: dt.date) -> float | None:
    """The close of a stock or index on that day; None while it is not known."""
    try:
        bars = page_stocks.bars(key, now.date().isoformat(), token, url)
        found = bars["Close"][[d.date() == day for d in pd.to_datetime(bars.index)]]
        return float(found.iloc[-1]) if len(found) else None
    except Exception as exc:
        LOGGER.warning("no close for an ended contract (%s)", type(exc).__name__)
        return None


st.title("My practice trades")
st.caption("Buy and sell with pretend money at the real prices of this moment, with all taxes and charges. No order is ever sent. Futures and options are begun on their own pages, where the lots stand.")
try:
    if not url.startswith(("postgresql://", "postgres://")):
        raise journal.PositionError("The database is not configured on this server, so no practice trade can be kept")
    book = journal.PositionRepository(ProductionRepository(url, schema_mode="validate", enforce_restricted_role=True))
    stored = book.choices(_owner())
    capital = float(stored.get("sb_investment_capital") or 0)
    trades = book.practice(_owner())
    for one in trades:          # contracts whose last day is over are settled at the close of what is behind them
        if one["left_at"] is None and practice.ended(one, now) and (close := _close_of(one["behind_key"], one["expiry"])):
            book.end_practice(_owner(), one["trade_id"], leave=round(practice.worth_at_the_end(one, close), 4))
            st.session_state["practice_read_again"] = True
    if st.session_state.pop("practice_read_again", False):
        trades = book.practice(_owner())
except Exception as exc:
    if not isinstance(exc, journal.PositionError):
        LOGGER.exception("practice trades not read")
    st.error(str(exc) if isinstance(exc, journal.PositionError) else f"Your practice trades could not be read ({type(exc).__name__}). See the server log.")
    st.stop()

if done := st.session_state.pop("practice_done", None):
    st.success(done)
st.markdown(practice.in_words(practice.summary(trades)))
mine = {k: usual for k, (usual, _, _) in my_settings.CHOICES.items()} | my_settings.usable(stored)
risk_pct = float(mine["sb_max_risk_pct"])
if capital > 0:
    loss_limit.practice_line(st, trades, now, mine)
session = fv.in_nse_session(now)
doors = st.container(horizontal=True)
for words, view in (("Practise with futures", "Futures & Derivatives"), ("Practise with options", "Options & Derivatives Chain")):
    if doors.button(words, key=f"practice_{view[:3]}"):
        app_menu.go(st, app_menu.TERMINAL, **{"primary_section": "Today's Picks", "subpage_Today's Picks": view})
practice.offer(st, choices={f"{s}: {row['name']}": {"kind": "share", "label": s, "instrument_key": f"NSE_EQ|{row['isin']}", "lot": 1} for s, row in sorted(members.items())}, fetch=_fetch, book=book, owner=_owner,
               now=now, open_now=session, capital=capital, key="share", expanded=True, risk_pct=risk_pct)

going = [t for t in trades if t["left_at"] is None]
st.subheader(f"Open ({len(going)})")
if not going:
    st.info("No practice trade is open.")
else:
    tied = practice.tied_up(going)
    if capital > 0 and tied > capital:
        st.warning(f"Pretend money in open shares and options: ₹{tied:,.0f}, more than your real ₹{capital:,.0f}. With your own account you could not hold all of them.")
    for words in review.one_bet(going, {f"NSE_EQ|{row['isin']}": row["industry"] for row in members.values()}):
        st.warning(words)
    answer = _fetch({str(t["trade_id"]): t["instrument_key"] for t in going if not practice.ended(t, now)})
    if "error" in answer:
        st.warning(f"The prices could not be read ({answer['error']}).")
    for t in going:
        left, right = st.columns([5, 1], vertical_alignment="center")
        begun = f"**{t['label']}** · {'bought' if t['bought_first'] else 'sold first'} {t['units']} at ₹{float(t['entry']):,.2f} on {t['entered_at'].astimezone(IST):%d %b, %H:%M}" + "".join(f", {name} ₹{float(t[name]):,.2f}" for name in ("stop", "target") if t[name] is not None)
        if practice.ended(t, now):
            left.markdown(begun + " · ended, waiting for the closing price")
            continue
        quote = answer.get("quotes", {}).get(str(t["trade_id"]), {})
        last = quote.get("last_price")
        try:
            if not session:
                raise ValueError
            (price, _), said = practice.fill(quote, t["units"], not t["bought_first"]), "if left now at"
        except ValueError:          # nobody to trade with: the last price says about where it stands, not what one would get
            price, said = float(last) if isinstance(last, (int, float)) and last > 0 else None, "cannot be left now; at the last price of"
        if price is None:
            left.markdown(begun + " · no price now")
            continue
        found = practice.result(t, price, now.date())
        left.markdown(begun + f" · {said} ₹{price:,.2f}: **{practice.rupees(found['after'])}** after ₹{found['costs']:,.0f} of costs")
        if review.stop_reached(t, price):
            left.error(f"Your stop of ₹{float(t['stop']):,.2f} is reached. Your plan says: leave now.")
        if right.button("Leave", key=f"practice_off_{t['trade_id']}", disabled=not session, help=None if session else practice.CLOSED):
            try:
                price, enough = practice.fill(quote, t["units"], not t["bought_first"])
                book.end_practice(_owner(), t["trade_id"], leave=round(price, 4))
                st.session_state["practice_done"] = f"{t['label']} left at ₹{price:,.2f}." + ("" if enough else " The visible orders were fewer than that: a real order would get a worse price.")
                st.rerun()
            except ValueError as exc:
                st.warning(f"{exc}.")
            except Exception as exc:
                LOGGER.exception("practice trade not ended")
                st.error(f"It could not be ended ({type(exc).__name__}). See the server log.")

own_rule.show(st, book, _owner, trades, now)
review.show(st, trades, capital, risk_pct)
if over := [t for t in trades if t["left_at"] is not None]:
    st.subheader("Ended")
    rows = []
    for t in over:
        found = practice.result(t, float(t["leave"]), t["left_at"].astimezone(IST).date())
        rows.append({"what": t["label"], "way": "bought" if t["bought_first"] else "sold first", "units": t["units"], "in at": float(t["entry"]), "out at": float(t["leave"]), "before costs, ₹": round(found["before"]), "costs, ₹": round(found["costs"]), "after costs, ₹": round(found["after"]),
                     "begun": t["entered_at"].astimezone(IST).strftime("%d %b, %H:%M"), "ended": t["left_at"].astimezone(IST).strftime("%d %b, %H:%M")})
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
