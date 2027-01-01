"""Technical analysis page: one stock's (or NIFTY 50's) daily bars read through 140+ indicators, reference levels, candle patterns, three timeframes, the calm / stress regime, stored corporate actions and the swing-setup state.
Research display only: no orders, no Buy / Sell label. Corporate actions are read from the database in a READ ONLY transaction; without it the rest of the page still works. The words are conventions (RSI 70, ADX 25, ...), not recommendations, and nothing here is validated or scored.

Security: Streamlit runs each page as its own script, so this page signs the user in itself, with the app's own gate, before reading anything (a page without it would be open to anyone with the link)."""
import streamlit as st

st.set_page_config(layout="wide", page_title="Technical analysis")

from deployment_security import require_streamlit_auth  # noqa: E402

require_streamlit_auth(st)

import datetime as dt  # noqa: E402
import hashlib  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402

import pandas as pd  # noqa: E402

import app_menu  # noqa: E402
import corporate_actions_view as cav  # noqa: E402
import candle_relay  # noqa: E402
import nse_industry  # noqa: E402
import one_company as oc  # noqa: E402
import opening_range as orb  # noqa: E402
import page_charts  # noqa: E402
import page_stocks  # noqa: E402
import price_picture  # noqa: E402
import research_labels as rl  # noqa: E402
import scan_guard as guard  # noqa: E402
import swing_setups as setups  # noqa: E402
import technical_view as tv  # noqa: E402
import volume_profile as vp  # noqa: E402
from daily_candles import NIFTY_KEY  # noqa: E402

LOGGER = logging.getLogger("technical_page")
PAPER_COST_PCT = 0.20          # a round trip in a stock the same day, as in PREREG6 and PREREG7
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
STALE_DAYS = 10
INDEX_LABEL = "NIFTY 50 (index)"


def _secret(*names: str) -> str:
    """The first configured server-side value among `names` (environment first, then Streamlit secrets); never shown or put in a widget."""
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


@st.cache_resource(show_spinner=False)
def _repository(url: str):
    """One repository for the process, restricted-role and schema checks on (the same settings as the app's own)."""
    from production_repository import ProductionRepository
    return ProductionRepository(url, schema_mode="validate", enforce_restricted_role=True)


@st.cache_data(ttl=3600, show_spinner=False)
def _actions(_url: str, identity: str) -> tuple[list, list]:
    """Every stored corporate action, the provider's and NSE's own list, kept an hour. `identity` (a one-way tag of the database URL) is the cache key; a failure raises, so it is never cached."""
    import fundamentals_view
    repo = _repository(_url)
    return fundamentals_view.read_actions(repo), fundamentals_view.read_ex_dates(repo)


@st.cache_data(ttl=900, show_spinner=False, max_entries=20)
def _wide(bars: pd.DataFrame, bench: pd.Series | None) -> pd.DataFrame:
    """Every indicator column, kept 15 minutes so the chart slider and the group filter do not work them out again."""
    return tv.indicators(bars, benchmark_close=bench)


@st.cache_data(ttl=900, show_spinner=False)
def _regime(close: pd.Series) -> dict:
    """The calm / stress reading, kept 15 minutes (the fit takes a second or more on long histories)."""
    return tv.regime(close)


@st.cache_data(ttl=60, show_spinner=False)
def _minutes(key: str, day_iso: str, _token_value: str) -> pd.DataFrame:
    """One stock's minute bars of one day, kept a minute; read within the share of `scan_guard`."""
    return guard.guarded(lambda k: orb.fetch_minutes(candle_relay.client(_secret("DATABASE_URL")), _token_value, k, dt.date.fromisoformat(day_iso), now=dt.datetime.now(IST)), key)


@st.cache_data(ttl=300, show_spinner=False)
def _profile(key: str, sessions: int, day_iso: str, _token_value: str) -> dict:
    """The volume by price of a stock's last sessions, kept five minutes; read within the share of `scan_guard`."""
    return vp.profile(guard.guarded(lambda k: vp.read(candle_relay.client(_secret("DATABASE_URL")), _token_value, k, sessions, now=dt.datetime.now(IST)), key))


st.title("Technical analysis (research)")
st.caption("Conventional indicator readings on daily bars. Descriptive only: no orders, no Buy / Sell label, and nothing here is validated or a signal.")

members = page_stocks.members(_secret("DATABASE_URL"))
token = _secret("UPSTOX_ANALYTICS_TOKEN", "UPSTOX_TOKEN")
now = dt.datetime.now(IST)
def _corrected(symbol: str, found: pd.DataFrame) -> tuple:
    """(the bars without the steps of splits and bonuses the provider missed, the stored corporate actions, the missed ones) of one stock; a failed read raises."""
    url = _secret("DATABASE_URL")
    told, listed = _actions(url, hashlib.sha256(url.encode("utf-8")).hexdigest()[:16])
    stored = [r for r in told if r["isin"] in (members[symbol]["isin"], nse_industry.members().get(symbol, {}).get("isin"))]          # a split may be stored under the old code
    actions, missed = cav.review(cav.combine(stored, [r for r in listed if r["symbol"] == symbol]), found, today)
    return cav.correct(found, missed, today), actions, missed


today = now.date().isoformat()
if not token:
    st.warning("The Upstox token is not configured on the server: prices are unavailable.")
    st.stop()
if guard.blocked(now):
    st.info(guard.SAID)
    st.stop()
names = {s: f"{s}: {row['name']}" for s, row in sorted(members.items())}
app_menu.arrive(st, "chart_stock", [INDEX_LABEL, *names])
choice = st.selectbox("Instrument", [INDEX_LABEL] + list(names), format_func=lambda s: names.get(s, s), key="chart_stock")
key = NIFTY_KEY if choice == INDEX_LABEL else "NSE_EQ|" + members[choice]["isin"]
try:
    bars = page_stocks.bars(key, today, token, _secret("DATABASE_URL"))
except PermissionError:
    st.error("Upstox rejected the server's token: prices are unavailable until it is renewed.")
    st.stop()
except guard.ScanWindowOpen:
    st.info(guard.SAID)
    st.stop()
except Exception as exc:
    st.error(f"Daily prices could not be read for {choice} ({guard.reason(exc)}).")
    st.stop()
bench = None
if choice != INDEX_LABEL:
    try:
        bench = page_stocks.bars(NIFTY_KEY, today, token, _secret("DATABASE_URL"))["Close"]
    except guard.ScanWindowOpen:     # the guard also runs inside page_stocks.bars, before every attempt
        st.caption("The live scan started, so NIFTY's bars were not read: relative strength is not shown.")
    except Exception:
        st.caption("NIFTY's bars could not be read: relative strength is not shown.")
if len(bars) < tv.MIN_BARS:
    st.info(f"Only {len(bars)} daily bars are available (at least {tv.MIN_BARS} are needed).")
    st.stop()
actions, actions_note, unsure = pd.DataFrame(), "Not applicable to an index.", []          # unsure: this stock when its splits could not be checked
if choice != INDEX_LABEL:
    actions_note = "No corporate action is stored for this stock inside its price history."
    url = _secret("DATABASE_URL")
    if not url.startswith(("postgresql://", "postgres://")):
        actions_note = "The database is not configured on this server, so stored corporate actions cannot be checked."
        unsure = [choice]
    else:
        try:
            bars, actions, missed = _corrected(choice, bars)
            if missed:
                st.warning("The price history had missed " + ", ".join(f"{a['purpose']} ({a['ex_date']})" for a in missed) + ": earlier prices are corrected on this page.")
        except Exception as exc:     # an extra check: its failure must not take the page down
            LOGGER.exception("corporate action check failed")
            actions, actions_note, unsure = pd.DataFrame(), f"Stored corporate actions could not be checked ({type(exc).__name__}). See the server log.", [f"{choice} ({type(exc).__name__})"]
last_day = pd.Timestamp(bars.index[-1]).date()
if (dt.date.fromisoformat(today) - last_day).days > STALE_DAYS:
    st.warning(f"The last bar is from {last_day}: the stock may be suspended, so every reading below is stale.")
wide = _wide(bars, bench)
change = (bars["Close"].iloc[-1] / bars["Close"].iloc[-2] - 1.0) * 100.0
left, mid, right = st.columns(3)
left.metric("Last close", f"{bars['Close'].iloc[-1]:,.2f}", f"{change:+.2f}%")
mid.metric("Bar date", str(last_day))
right.metric("Daily bars read", f"{len(bars):,}")

chart, read, level, frames, extras, opening_tab, volume_tab, regime_tab, actions_tab, compare_tab = st.tabs(["Chart", "Readings", "Levels", "Timeframes", "Patterns and setup", "Opening range", "Volume by price", "Calm or stress", "Corporate actions", "Compare"])
with chart:
    span = st.radio("One candle is", ["a day", "a week"], horizontal=True)
    try:
        known, until = page_stocks.with_today(bars, lambda: _minutes(key, today, token), now)
    except Exception as exc:          # an extra: the finished days are drawn without it
        known, until = bars, None
        st.caption(f"Today's candle could not be read ({guard.reason(exc)}).")
    candles = (known if span == "a day" else tv.resample(known, "W-FRI")).tail(price_picture.MOST_BARS)
    if until:
        st.caption(f"The last candle is today's until {until:%H:%M}: it is not finished, and neither is what it seems to break. The other tabs use finished days only.")
    if len(candles) >= price_picture.LEAST_BARS:
        st.iframe(price_picture.page(candles, bench, now.date()), height=price_picture.HEIGHT, alt=f"Price chart of {choice} with gaps, order blocks and breaks")
        for sentence in price_picture.words(candles, price_picture.zones(candles)):
            st.write(sentence)
        st.caption("Drag to move, pinch or scroll to zoom, press a button to show or hide a layer. A gap, order block, break or sweep is a description of past prices and no signal: "
                   "'NIFTY beside it' begins at the stock's own first price in the chart, so the distance shows who did better since. "
                   "none has passed a test here. A turning point counts from two candles after it, when it could be known. Chart: [TradingView](https://www.tradingview.com/) Lightweight Charts.")
    else:
        st.write("Too few candles for this chart.")
    with st.expander("The older chart, with Bollinger bands"):
        top = min(len(wide), 750)
        shown = st.slider("Bars shown", 60, top, min(250, top)) if top > 60 else top     # a slider needs min < max
        st.plotly_chart(tv.figure(wide, shown), width="stretch")
with read:
    table = tv.readings(wide)
    pick = st.multiselect("Groups", list(dict.fromkeys(table["group"])), default=list(dict.fromkeys(table["group"])))
    st.dataframe(table[table["group"].isin(pick)].round(2), hide_index=True, width="stretch")
    st.caption("Zones use the usual conventions (RSI 70 / 30, ADX 25, MFI 80 / 20, ...). A zone describes where the value sits, not what the price will do. "
               "n/a means the indicator needs more bars than are available.")
with level:
    st.dataframe(tv.levels(bars, wide).round(2), hide_index=True, width="stretch")
    st.caption("Reference prices only (averages, channel, 52-week range, pivots of the last bar, 60-bar Fibonacci grid, latest swing points). Nearest to the close first.")
with frames:
    mtf = tv.multi_timeframe(bars)
    st.dataframe(mtf.round(2), width="stretch")
    count = tv.alignment(mtf)
    st.write(f"Above the 20-bar average in {count['above_sma20']} of {count['of']} timeframes; MACD histogram positive in {count['macd_positive']} of {count['macd_of']}; "
             f"RSI above 50 in {count['rsi_above_50']} of {count['rsi_of']}.")
    st.caption("Weekly and monthly bars are built from the daily bars; the newest one may be an unfinished week or month. Intraday timeframes are not shown here.")
with extras:
    st.subheader(f"Candle patterns, last {tv.PATTERN_BARS} bars")
    found = tv.candle_patterns(wide)
    if len(found):
        st.dataframe(found, hide_index=True, width="stretch")
    else:
        st.write("None flagged.")
    st.subheader("Swing setup (VCP, not validated)")
    state = setups.setup_state(bars) if choice != INDEX_LABEL else None
    if state:
        st.dataframe(pd.DataFrame([state]).round(2), hide_index=True, width="stretch")
        st.caption("Levels are estimates at today's ATR. The pre-registered replay decides whether this setup is worth anything; until then it is only displayed.")
    elif choice == INDEX_LABEL:
        st.write("Not applicable to an index.")
    elif len(bars) < tv.SETUP_MIN_BARS:
        st.write(f"Too little history for a setup read: {len(bars)} daily bars, at least {tv.SETUP_MIN_BARS} are needed.")
    else:
        st.write("No setup forming or fired at the last close.")
with opening_tab:
    st.write("One day replayed: in when a minute closes outside the opening range, stop at its other side, out at 15:10.")
    if choice == INDEX_LABEL:
        st.info("Stocks only: NIFTY's minute history is kept unread for a later study.")
    else:
        o1, o2 = st.columns(2)
        orb_day = o1.date_input("Day", value=bars.index[-1].date(), min_value=orb.FIRST_DAY, max_value=now.date(), key="orb_day")
        orb_minutes = o2.selectbox("Opening range (minutes)", orb.RANGES, index=1, key="orb_minutes")
        asked = (key, orb_day, orb_minutes)
        if st.button("Replay the day", key="orb_run"):
            st.session_state.pop("orb_kept", None)
            try:
                minutes = _minutes(key, orb_day.isoformat(), token)
                found = orb.replay(minutes, orb_minutes, over=orb_day < now.date() or now.time() >= orb.CLOSE)
                st.session_state["orb_kept"] = (asked, found, orb.exits(minutes, found) if "exit" in found else None)
            except ValueError as exc:
                st.info(f"Not shown: {exc}.")
            except PermissionError:
                st.error("Upstox rejected the server's token: prices are unavailable until it is renewed.")
            except guard.ScanWindowOpen:
                st.info(guard.SAID)
            except Exception as exc:
                LOGGER.exception("minute bars failed")
                st.error(f"Minute prices could not be read ({guard.reason(exc)}).")
        kept = st.session_state.get("orb_kept")
        if kept and kept[0] == asked:          # stays while other tabs are used; gone when the stock, day or range changes
            result = kept[1]
            st.write(f"Opening range {result['low']:,.2f} to {result['high']:,.2f}.")
            if "exit" not in result:
                st.info({"WAITING": "No minute has closed outside it so far today.", "NO_BREAKOUT": "No minute closed outside it by 14:30: no trade.", "NO_ENTRY": "It broke out, but the next minute opened back beyond the stop: no trade."}.get(result["status"], "It has just broken out: the entry minute is not finished yet."))
            else:
                w1, w2, w3, w4 = st.columns(4)
                w1.metric("Side", result["side"], f"broke out {result['trigger_at']:%H:%M}", delta_color="off")
                w2.metric("In", f"{result['entry']:,.2f}", f"{result['entry_at']:%H:%M}, stop {result['stop']:,.2f}", delta_color="off")
                w3.metric("Last price" if result["status"] == "OPEN" else "Out", f"{result['exit']:,.2f}", f"{result['exit_at']:%H:%M}, {result['reason']}", delta_color="off")
                w4.metric("Result before costs", f"{result['result_pct']:+.2f}%", f"{result['result_R']:+.2f} R", delta_color="off")
                st.write("The same trade under other same-day exits, before costs:")
                st.dataframe(kept[2].round(2), hide_index=True, width="stretch")
                if result["missing"]:
                    st.warning(f"{result['missing']} minute(s) are missing while the trade was on: the real path may differ.")
        with st.form("own_trade"):
            st.write("Follow a paper trade of your own on that day's minute prices. No order is placed and nothing is stored.")
            t1, t2, t3, t4 = st.columns(4)
            own_side = t1.selectbox("Side", ["long", "short"])
            own_entry = t2.number_input("In at", min_value=0.0, value=0.0, format="%.2f")
            own_at = t3.time_input("Time (IST)", value=dt.time(9, 45), step=60)
            own_stop = t4.number_input("Stop", min_value=0.0, value=0.0, format="%.2f")
            follow = st.form_submit_button("Follow it")
        if follow:
            try:
                own, gaps = orb.own_trade(_minutes(key, orb_day.isoformat(), token), own_side, own_entry, own_at, own_stop)
                st.dataframe(own.assign(**{f"after {PAPER_COST_PCT:.2f}% costs": own["result %"] - PAPER_COST_PCT}).round(2), hide_index=True, width="stretch")
                if gaps:
                    st.warning(f"{gaps} minute(s) are missing after the entry: the real path may differ.")
            except ValueError as exc:
                st.info(f"Not shown: {exc}.")
            except PermissionError:
                st.error("Upstox rejected the server's token: prices are unavailable until it is renewed.")
            except guard.ScanWindowOpen:
                st.info(guard.SAID)
            except Exception as exc:
                LOGGER.exception("minute bars failed")
                st.error(f"Minute prices could not be read ({guard.reason(exc)}).")
        st.caption("One day says nothing about the rule. Costs and slippage are left out, and on many days they are larger than the move.")
with volume_tab:
    st.write("At which prices the shares changed hands: each minute's shares are spread over its low to high.")
    if choice == INDEX_LABEL:
        st.info("Stocks only: an index has no shares of its own.")
    else:
        sessions = st.selectbox("Sessions", vp.SESSIONS, index=1, key="vp_sessions", help="The newest ones; today's finished minutes count as a session.")
        if st.button("Show volume by price", key="vp_run"):
            st.session_state.pop("vp_kept", None)
            try:
                st.session_state["vp_kept"] = ((key, sessions), _profile(key, sessions, now.date().isoformat(), token))
            except ValueError as exc:
                st.info(f"Not shown: {exc}.")
            except PermissionError:
                st.error("Upstox rejected the server's token: prices are unavailable until it is renewed.")
            except guard.ScanWindowOpen:
                st.info(guard.SAID)
            except Exception as exc:
                LOGGER.exception("volume by price failed")
                st.error(f"Minute prices could not be read ({guard.reason(exc)}).")
        shown_profile = st.session_state.get("vp_kept")
        if shown_profile and shown_profile[0] == (key, sessions):
            held = shown_profile[1]
            v1, v2, v3 = st.columns(3)
            v1.metric("Busiest price", f"{held['busiest']:,.2f}")
            v2.metric("70% of shares from", f"{held['low']:,.2f}")
            v3.metric("to", f"{held['high']:,.2f}")
            st.write(vp.words(held))
            by_price = held["table"].iloc[::-1]  # the highest price on top; a horizontal chart swaps its two labels
            st.bar_chart(by_price.set_index(by_price["price"].round(2))["% of shares"], horizontal=True, sort=False, x_label="price", y_label="% of shares")
            st.caption(f"{len(held['sessions'])} session(s): {held['sessions'][0]:%d %b} to {held['sessions'][-1]:%d %b}. A stock often moves slowly where much was traded and quickly where little was. That is a common belief, not tested here, and no signal.")
with regime_tab:
    mood = _regime(bars["Close"])
    if mood["status"] != "OK":
        st.info(f"No reading: the calm / stress model gave no usable answer on this history ({mood['status'].replace('_', ' ').lower()})." + (" It needs at least 251 daily bars." if mood["status"] == "INSUFFICIENT_HISTORY" else ""))
    else:
        r1, r2, r3 = st.columns(3)
        r1.metric("Now", mood["regime"].title(), f"{mood['probability']:.0%} probability", delta_color="off")
        r2.metric("Stress days in the last 60", mood["stress_days_60"])
        r3.metric("Usual length of this state", "n/a" if mood["usual_run"] is None else f"{mood['usual_run']:.0f} sessions")
        st.caption("A two-state model sorts days by how large the daily moves are. Stress means big moves in either direction, not a falling price. "
                   "It is fitted on the whole history shown, so past days describe and do not test. Not a signal, and nothing else in the app reads it.")
    try:
        trendiness = rl.hurst(bars["Close"])
    except ValueError as exc:
        st.write(f"Trending or snapping back: not shown ({exc}).")
    else:
        st.write(f"Hurst exponent {trendiness:.2f}: " + ("leans towards trending" if trendiness > 0.55 else "leans towards snapping back" if trendiness < 0.45 else "no different from a random walk") + ".")
        st.caption("Above 0.55 moves have tended to continue, below 0.45 to reverse, over the whole history shown. A noisy measure that describes the past.")
with actions_tab:
    if actions.empty:
        st.info(actions_note)
    else:
        st.dataframe(actions.round(4), hide_index=True, width="stretch")
        st.caption("Stored bonus, split, dividend and rights records. A bonus or split counts as missed only when the ex-date price sits where an uncorrected history would put it. "
                   "Price factor multiplies the prices before the ex-date. Dividends are never adjusted into prices.")
with compare_tab:
    st.write("Up to five on one chart, all starting at 100 on the same day: what ₹100 in each became, without dividends.")
    beside = st.multiselect("Compare with", [s for s in [INDEX_LABEL, *names] if s != choice], max_selections=4, format_func=lambda s: names.get(s, s), key="chart_beside")
    span = st.segmented_control("Since", list(oc.SPANS), default="1 year", key="chart_beside_span") or "1 year"
    if beside:
        closes, unread, unchecked = {choice: oc.usable_bars(bars)[0]["Close"]}, [], list(unsure)
        for other in beside:
            try:
                found = page_stocks.bars(NIFTY_KEY if other == INDEX_LABEL else "NSE_EQ|" + members[other]["isin"], today, token, _secret("DATABASE_URL"))
            except guard.ScanWindowOpen:
                unread.append(f"{other} (the live scan runs)")
                continue
            except Exception as exc:
                unread.append(f"{other} ({guard.reason(exc)})")
                continue
            if other != INDEX_LABEL:
                try:
                    found = _corrected(other, found)[0]
                except Exception as exc:          # an extra check, as for the stock of this page
                    unchecked.append(f"{other} ({type(exc).__name__})")
            closes[other] = oc.usable_bars(found)[0]["Close"]
        if unchecked:
            st.caption("Splits could not be checked for " + ", ".join(unchecked) + ".")
        if unread:
            st.warning("Not read: " + "; ".join(unread) + ".")
        side, short = oc.compared(closes, oc.SPANS[span])
        if len(side) < 2:
            st.info("These have no two days in common.")
        else:
            page_charts.line(st, side, "100 = first day shown", decimals=1)
            st.dataframe(oc.compared_table(side), hide_index=True, width="stretch", column_config={"change %": st.column_config.NumberColumn(format="%+.1f"), "deepest fall %": st.column_config.NumberColumn(format="%.1f"), "ups and downs in a year %": st.column_config.NumberColumn(format="%.0f")})
            if short:
                st.caption(f"The chart begins on {side.index[0]:%d %b %Y}: {', '.join(short)} has no comparable price before.")
            st.caption("Who was ahead in the past need not stay ahead: no rule here that buys the strongest has passed a test.")
