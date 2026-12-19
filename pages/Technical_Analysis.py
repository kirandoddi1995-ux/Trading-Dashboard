"""Technical analysis page: one stock's (or NIFTY 50's) daily bars read through 140+ indicators, reference levels, candle patterns, three timeframes and the swing-setup state.
Research display only: no orders, no Buy / Sell label, no database. The words are conventions (RSI 70, ADX 25, ...), not recommendations, and nothing here is validated or scored.

Security: Streamlit runs each page as its own script, so this page signs the user in itself, with the app's own gate, before reading anything (a page without it would be open to anyone with the link)."""
import streamlit as st

st.set_page_config(layout="wide", page_title="Technical analysis")

from deployment_security import require_streamlit_auth  # noqa: E402

require_streamlit_auth(st)

import datetime as dt  # noqa: E402
import os  # noqa: E402

import pandas as pd  # noqa: E402

import nse_industry  # noqa: E402
import scan_guard as guard  # noqa: E402
import swing_setups as setups  # noqa: E402
import technical_view as tv  # noqa: E402
from daily_candles import NIFTY_KEY  # noqa: E402

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
HISTORY_DAYS = 1500                      # about six years: enough for 20 monthly bars and the 200-day average
STALE_DAYS = 10
INDEX_LABEL = "NIFTY 50 (index)"


def _token() -> str:
    """The app's server-side Upstox token (same order as app.py); never shown or put in a widget."""
    for name in ("UPSTOX_ANALYTICS_TOKEN", "UPSTOX_TOKEN"):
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
    """One instrument's cleaned daily bars, kept for 15 minutes (the token is left out of the cache key)."""
    import momentum_paper as paper
    today = dt.date.fromisoformat(today_iso)
    return tv.clean_bars(guard.guarded(paper.upstox_loader(_token_value, today=today, days=HISTORY_DAYS, attempts=1), key))


st.title("Technical analysis (research)")
st.caption("Conventional indicator readings on daily bars. Descriptive only: no orders, no Buy / Sell label, and nothing here is validated or a signal.")

members = nse_industry.members()
token = _token()
now = dt.datetime.now(IST)
today = now.date().isoformat()
if not token:
    st.warning("The Upstox token is not configured on the server: prices are unavailable.")
    st.stop()
if guard.blocked(now):
    st.info("The live scan (10:07 / 14:37 IST) shares the Upstox quota, so prices are not read from 15 minutes before it starts until it ends: try again after it.")
    st.stop()
names = {s: f"{s}: {row['name']}" for s, row in sorted(members.items())}
choice = st.selectbox("Instrument", [INDEX_LABEL] + list(names), format_func=lambda s: names.get(s, s))
key = NIFTY_KEY if choice == INDEX_LABEL else "NSE_EQ|" + members[choice]["isin"]
try:
    bars = _bars(key, today, token)
except PermissionError:
    st.error("Upstox rejected the server's token: prices are unavailable until it is renewed.")
    st.stop()
except guard.ScanWindowOpen:
    st.info("The live scan is about to start or running, so the read was stopped. Try again after it ends.")
    st.stop()
except Exception as exc:
    st.error(f"Daily prices could not be read for {choice} ({type(exc).__name__}).")
    st.stop()
bench = None
if choice != INDEX_LABEL:
    try:
        bench = _bars(NIFTY_KEY, today, token)["Close"]
    except guard.ScanWindowOpen:     # the guard also runs inside _bars, before every attempt
        st.caption("The live scan started, so NIFTY's bars were not read: relative strength is not shown.")
    except Exception:
        st.caption("NIFTY's bars could not be read: relative strength is not shown.")
if len(bars) < tv.MIN_BARS:
    st.info(f"Only {len(bars)} daily bars are available (at least {tv.MIN_BARS} are needed).")
    st.stop()
last_day = pd.Timestamp(bars.index[-1]).date()
if (dt.date.fromisoformat(today) - last_day).days > STALE_DAYS:
    st.warning(f"The last bar is from {last_day}: the stock may be suspended, so every reading below is stale.")
wide = tv.indicators(bars, benchmark_close=bench)
change = (bars["Close"].iloc[-1] / bars["Close"].iloc[-2] - 1.0) * 100.0
left, mid, right = st.columns(3)
left.metric("Last close", f"{bars['Close'].iloc[-1]:,.2f}", f"{change:+.2f}%")
mid.metric("Bar date", str(last_day))
right.metric("Daily bars read", f"{len(bars):,}")

chart, read, level, frames, extras = st.tabs(["Chart", "Readings", "Levels", "Timeframes", "Patterns and setup"])
with chart:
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
