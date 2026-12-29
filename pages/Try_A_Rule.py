"""Try a rule: an idea of the owner's on one stock's old prices, with 64 settings at once, against holding the stock and against chance (`try_rule.py`). No order, no signal, nothing kept."""
import streamlit as st

st.set_page_config(layout="wide", page_title="Try your own rule", page_icon=":material/experiment:")

from deployment_security import require_streamlit_auth  # noqa: E402

require_streamlit_auth(st)

import datetime as dt  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402

import pandas as pd  # noqa: E402

import page_charts  # noqa: E402
import page_stocks  # noqa: E402
import scan_guard as guard  # noqa: E402
import trade_cost  # noqa: E402
import try_rule  # noqa: E402

LOGGER = logging.getLogger("try_rule_page")
DAYS, MONEY = 3600, 50_000.0          # about ten years; the size of trade the fixed charges are spread over


def _secret(*names: str) -> str:
    """The first configured server-side value among `names` (environment first, then Streamlit secrets); never shown."""
    for name in names:
        try:
            if value := os.environ.get(name) or st.secrets.get(name, ""):
                return str(value)
        except Exception:
            LOGGER.debug("no secrets file")
    return ""


@st.cache_data(ttl=3600, show_spinner=False)
def _long(key: str, today_iso: str, _token_value: str, _url: str) -> pd.DataFrame:
    """Ten years of one stock's finished days, kept an hour; a failure is never kept."""
    import candle_relay
    import momentum_paper as paper
    import technical_view as tv
    load = paper.upstox_loader(_token_value, today=dt.date.fromisoformat(today_iso), days=DAYS, attempts=1, client=candle_relay.client(_url))
    return page_stocks.with_newest(lambda k: tv.clean_bars(guard.guarded(load, k)), [key], _token_value, _url)(key)


def _map(found: dict, names: tuple[str, str]) -> None:
    """All settings as coloured fields: green did better than holding the stock, red worse."""
    import altair as alt
    table = found["table"]
    most = max(float(table["against"].abs().max()), 1.0)
    chart = alt.Chart(table).mark_rect().encode(x=alt.X("first:O", title=names[0]), y=alt.Y("second:O", title=names[1]), color=alt.Color("against:Q", title="points against holding", scale=alt.Scale(domain=[-most, 0, most], range=["#b91c1c", "#1f2937", "#16a34a"]), legend=alt.Legend(orient="bottom")),
                                                tooltip=[alt.Tooltip("first:O", title=names[0]), alt.Tooltip("second:O", title=names[1]), alt.Tooltip("yearly:Q", title="% a year", format="+.1f"), alt.Tooltip("against:Q", title="against holding", format="+.1f")])
    st.altair_chart(chart.properties(height=340), width="stretch")


url, token = _secret("DATABASE_URL"), _secret("UPSTOX_ANALYTICS_TOKEN", "UPSTOX_TOKEN")
members = page_stocks.members(url)
st.title("Try your own rule")
st.caption("Would your idea have worked on this stock's last ten years? Bought and sold at the next day's opening price, with all taxes and charges. Nothing here is advice and no order is sent.")
choices = {f"{s}: {row['name']}": f"NSE_EQ|{row['isin']}" for s, row in sorted(members.items())}
picked = st.selectbox("Stock", list(choices), index=None, placeholder="Type a name, for example Tata Steel")
rule = st.radio("Rule", list(try_rule.RULES))
setup = try_rule.RULES[rule]
left, right = st.columns(2)
first = left.select_slider(setup["first"][0], setup["first"][1], value=setup["start"][0], key=f"first_{rule[:8]}")
second = right.select_slider(setup["second"][0], setup["second"][1], value=setup["start"][1], key=f"second_{rule[:8]}")
if picked is None:
    st.info("Choose a stock to begin.")
    st.stop()
if not token:
    st.warning("The Upstox token is not configured on the server: prices are unavailable.")
    st.stop()
try:
    with st.spinner("Reading ten years of prices..."):
        bars = _long(choices[picked], dt.datetime.now(page_stocks.IST).date().isoformat(), token, url)
    price = float(bars["Close"].iloc[-1])
    units = max(int(MONEY / price), 1)
    side = trade_cost.round_trip(trade_cost.KINDS_OF_SHARES[0], price, price, units, 0.05)["all"] / units / price * 50.0
    found = try_rule.judge(rule, bars, (first, second), side)
except guard.ScanWindowOpen:
    st.info("The live scan is running and shares the price source. Try again in a few minutes.")
    st.stop()
except PermissionError:
    st.error("Upstox rejected the server's token: prices are unavailable until it is renewed.")
    st.stop()
except ValueError as exc:
    st.warning(f"This stock cannot be tried: {exc}.")
    st.stop()
except Exception as exc:
    LOGGER.exception("a rule could not be tried")
    st.error(f"The prices could not be read ({guard.reason(exc)}).")
    st.stop()

st.subheader("The answer", anchor=False)
st.markdown(try_rule.in_words(found))
a, b, c, d = st.columns(4)
a.metric("Your rule, a year", f"{found['yours']:+.1f}%", f"{found['yours'] - found['holding']:+.1f} against holding")
b.metric("Holding, a year", f"{found['holding']:+.1f}%")
c.metric("Deepest fall", f"{found['your_fall']:.0f}%", f"holding: {found['holding_fall']:.0f}%", delta_color="off", delta_arrow="off")
d.metric("Trades", f"{found['trades']}", f"in it {found['in_market_pct']:.0f}% of days", delta_color="off", delta_arrow="off")
st.caption(f"{found['from']:%d %b %Y} to {found['to']:%d %b %Y}, {found['years']:.1f} years. Each purchase or sale costs {side:.2f}%, as for a trade of about ₹{MONEY:,.0f}. Dividends, interest on waiting money and income tax are left out.")
page_charts.line(st, found["curves"], "1 rupee became")

st.subheader(f"All {found['tried']} settings at once", anchor=False)
_map(found, (setup["first"][0], setup["second"][0]))
st.markdown(f"- **{found['better_than_holding']} of {found['tried']}** settings did better than holding the stock.\n"
            f"- The best was **{found['best'][0]:g} and {found['best'][1]:g}** with {found['best_yearly']:+.1f}% a year. If the rule were worth nothing, the best of so many settings would look this good in **{found['best_luck_pct']:.0f} of 100** cases.\n"
            f"- Whoever had chosen the best setting of the first half ({found['first_best'][0]:g} and {found['first_best'][1]:g}) made **{found['first_best_then']:+.1f}%** a year from {found['half_from']:%B %Y} on, holding made {found['holding_then']:+.1f}%. It then stood at place {found['place_then']} of {found['tried']}.")
st.caption("One lone green field between red ones is luck. A rule worth a thought is green in a whole region and stays good in the second half.")
