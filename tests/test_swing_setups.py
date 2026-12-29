"""swing_setups (VCP rules, radar state), the Swing Radar page and company_news on synthetic bars.
The pre-registered replay and the drift study are tested in test_swing_setup_replay.py (main only: the live
`release` branch carries this file unchanged, without the replay's import tree)."""
import ast
import datetime as dt
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

import company_news
import momentum_paper as paper
import nse_industry
import swing_setups as setups
from daily_candles import NIFTY_KEY

RISE, BASE = 280, 10                      # sessions of steady rise, then a tight base, then the breakout


def _bars(after=None):
    """A steady uptrend, a 10-session tight base near the high, a breakout close on 2x volume, then
    `after` (closes as multiples of the breakout close; default: a climb through a 3R target)."""
    closes = [100 * 1.0025 ** i for i in range(RISE)]
    top = closes[-1]
    closes += [top] * BASE + [top * 1.02]
    after = after if after is not None else [1.03, 1.05, 1.08, 1.12, 1.15]
    closes += [closes[-1] * m for m in after]
    close = pd.Series(closes, index=pd.bdate_range("2020-01-01", periods=len(closes)))
    opens = close.shift(1).fillna(close.iloc[0])
    flat = (close.index >= close.index[RISE]) & (close.index < close.index[RISE + BASE])
    width = np.where(flat, 0.005, 0.01)
    volume = pd.Series(1_000_000.0, index=close.index)
    volume.iloc[RISE + BASE] = 2_000_000.0
    return pd.DataFrame({"Open": opens, "High": np.maximum(opens, close) * (1 + width),
                         "Low": np.minimum(opens, close) * (1 - width), "Close": close, "Volume": volume})


def _nifty(index, rising=True):
    """A NIFTY series on the same sessions, rising (above its SMA200) or falling (below it)."""
    step = 1.001 if rising else 0.999
    close = pd.Series([10_000 * step ** i for i in range(len(index))], index=index)
    return pd.DataFrame({"Open": close, "High": close * 1.002, "Low": close * 0.998, "Close": close})


def test_signal_fires_only_on_the_breakout_close():
    """The VCP signal is True on the breakout session and nowhere before it."""
    bars = _bars()
    fired = list(np.flatnonzero(setups.features(bars)["signal"].to_numpy()))
    assert fired[0] == RISE + BASE


def test_levels_refuse_invalid_or_too_wide_trades():
    """Stop at/above entry, NaN, or risk over 25% gives no trade; else 3R target."""
    assert setups.levels(100, 100) is None and setups.levels(100, float("nan")) is None
    assert setups.levels(100, 74) is None
    assert setups.levels(100, 95) == (95, 115)


def test_radar_state_forming_then_triggered():
    """Before the breakout the base is FORMING with its trigger; on the breakout close it is TRIGGERED."""
    bars = _bars()
    forming = setups.setup_state(bars.iloc[:RISE + BASE])
    assert forming["state"] == "FORMING"
    assert forming["trigger"] == pytest.approx(bars["High"].iloc[RISE:RISE + BASE].max())
    assert forming["stop"] < forming["close"] < forming["trigger"] + 1e-9
    triggered = setups.setup_state(bars.iloc[:RISE + BASE + 1])
    assert triggered["state"] == "TRIGGERED" and triggered["target_from_close"] > triggered["close"]
    assert setups.setup_state(bars.iloc[:200]) is None


# --- radar and its page ---------------------------------------------------------------------------------------

PAGE = Path(__file__).resolve().parents[1] / "pages" / "Swing_Radar.py"
MEMBERS = {"FORM": {"industry": "Capital Goods", "isin": "INE000000011", "name": "Form Ltd"},
           "FIRE": {"industry": "Power", "isin": "INE000000022", "name": "Fire Ltd"},
           "NONE": {"industry": "Healthcare", "isin": "INE000000033", "name": "None Ltd"},
           "GONE": {"industry": "Realty", "isin": "INE000000044", "name": "Gone Ltd"}}


def _loader(key):
    """FORM: a base waiting for its trigger; FIRE: fired at the last close; NONE: too short; GONE: fails."""
    bars = _bars()
    form = bars.iloc[:RISE + BASE].set_axis(bars.index[1:RISE + BASE + 1])      # ends on the same last session
    frames = {"NSE_EQ|INE000000011": form, "NSE_EQ|INE000000022": bars.iloc[:RISE + BASE + 1],
              "NSE_EQ|INE000000033": bars.iloc[:100], NIFTY_KEY: _nifty(bars.index[:RISE + BASE + 1])}
    if key not in frames:
        raise RuntimeError("HTTP 500")
    return frames[key]


def test_radar_sorts_states_and_lists_failures():
    """FORMING and TRIGGERED rows carry the symbol's NSE industry; a failed stock is listed, not dropped."""
    result = setups.radar(MEMBERS, _loader)
    assert [r["symbol"] for r in result["forming"]] == ["FORM"] and result["forming"][0]["industry"] == "Capital Goods"
    assert [r["symbol"] for r in result["triggered"]] == ["FIRE"]
    assert result["failed"] == [("GONE", "RuntimeError")]


def test_radar_lists_a_stock_whose_last_bar_is_not_the_last_session():
    """With NIFTY's last session given, a stock that stopped earlier (suspended, stale feed) is listed with its
    last day and never shown as FORMING or TRIGGERED; the others are scanned as before."""
    last = _bars().index[RISE + BASE]
    result = setups.radar(MEMBERS, _loader, last)
    assert [r["symbol"] for r in result["forming"]] == ["FORM"] and [r["symbol"] for r in result["triggered"]] == ["FIRE"]
    assert result["stale"] == [("NONE", str(_bars().index[99].date()))]
    earlier = setups.radar(MEMBERS, _loader, _bars().index[RISE + BASE - 1])
    assert not earlier["forming"] and not earlier["triggered"] and {s for s, _ in earlier["stale"]} == {"FORM", "FIRE", "NONE"}


def test_radar_stops_on_a_rejected_token():
    """A rejected token is not one stock's failure: the scan stops."""
    def rejected(key):
        """Upstox refusing the token."""
        raise PermissionError("rejected")
    with pytest.raises(PermissionError):
        setups.radar(MEMBERS, rejected)


def test_scan_windows_are_the_live_collector_windows():
    """Session days 09:55-10:40 and 14:25-15:10 IST are closed; weekends, NSE holidays and other times are open. A year without a reviewed calendar counts every weekday."""
    ist = dt.timezone(dt.timedelta(hours=5, minutes=30))
    assert setups.in_scan_window(dt.datetime(2026, 12, 7, 10, 7, tzinfo=ist))
    assert not setups.in_scan_window(dt.datetime(2026, 12, 7, 11, 0, tzinfo=ist))
    assert not setups.in_scan_window(dt.datetime(2026, 12, 6, 10, 7, tzinfo=ist))
    assert not setups.in_scan_window(dt.datetime(2026, 12, 25, 10, 7, tzinfo=ist))
    assert [setups.closed_day(dt.date(2028, 1, d)) for d in (3, 8)] == [False, True]
    assert setups.closed_day(dt.date(2026, 11, 8)) and not setups.closed_day(dt.date(2027, 10, 29))          # special sessions: a Sunday, and a Friday that keeps the scan's hours free


def test_radar_page_signs_in_first():
    """The page's first statements: streamlit, page config, the app's sign-in gate; no orders."""
    body = [n for n in ast.parse(PAGE.read_text(encoding="utf-8")).body
            if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
    assert ast.unparse(body[0]) == "import streamlit as st" and ast.unparse(body[1]).startswith("st.set_page_config(")
    assert ast.unparse(body[2]) == "from deployment_security import require_streamlit_auth"
    assert ast.unparse(body[3]) == "require_streamlit_auth(st)"
    text = PAGE.read_text(encoding="utf-8")
    assert "import app\n" not in text and "place_order" not in text


def _radar_page(monkeypatch, *, members, token, click, nifty_sessions=None, loader=None):
    """Run the radar page signed in (development auth), with fixture members, token and loader."""
    import streamlit as st
    st.cache_data.clear()
    monkeypatch.setattr(nse_industry, "members", lambda path=None: members)
    monkeypatch.setattr(paper, "upstox_loader", lambda token, today, days: loader or _loader)
    monkeypatch.setattr(setups, "in_scan_window", lambda now: False)
    monkeypatch.setattr(company_news, "headlines", lambda client, company, symbol, now: NEWS.get(symbol, {"unavailable": "HTTPError"}))
    monkeypatch.setattr(paper, "nifty_sessions", nifty_sessions or (lambda load, today: list(load(NIFTY_KEY).index)))
    for name in ("UPSTOX_ANALYTICS_TOKEN", "UPSTOX_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    if token:
        monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", token)
    monkeypatch.setenv("QUANT_ALLOW_INSECURE_LOCAL", "1")
    app = AppTest.from_file(str(PAGE), default_timeout=30)
    app.secrets["APP_ENV"] = "development"
    app.secrets["APP_AUTH_MODE"] = "disabled"
    app.run()
    if click:
        app.button[0].click().run()
    return app


def test_radar_page_states(monkeypatch):
    """No snapshot: says so. No token: says so. Scan: NIFTY gate, both tables, the failed stock, headlines."""
    empty = _radar_page(monkeypatch, members={}, token="t", click=False)
    assert not empty.exception and "nse_industries.json is not committed yet" in empty.info[0].value
    tokenless = _radar_page(monkeypatch, members=MEMBERS, token="", click=False)
    assert not tokenless.exception and "token is not configured" in tokenless.warning[0].value
    scanned = _radar_page(monkeypatch, members=MEMBERS, token="test-only", click=True)
    assert not scanned.exception
    assert scanned.metric[0].value == "Yes" and len(scanned.dataframe) == 3
    assert "FIRE" in scanned.dataframe[0].value.to_string() and "FORM" in scanned.dataframe[1].value.to_string()
    assert "could not be read yet" in scanned.warning[0].value          # these prices end in 2021
    assert "GONE (RuntimeError)" in scanned.warning[2].value and "NONE" in scanned.warning[1].value
    assert any(str(_bars().index[RISE + BASE].date()) in c.value for c in scanned.caption)
    # headlines for the first pick (FIRE): its flag and table; the tables survive the selectbox rerun
    assert scanned.selectbox[0].options == ["FIRE", "FORM"]
    assert scanned.warning[3].value == "Flags: RECENT_RESULTS" and "Q2 profit up" in scanned.dataframe[2].value.to_string()
    assert any("Headline tone" in c.value and "POSITIVE (+0.50, 1 headlines, few headlines)" in c.value for c in scanned.caption)
    switched = scanned.selectbox[0].select("FORM").run()
    assert not switched.exception and len(switched.dataframe) == 2
    assert "Headlines are unavailable right now (HTTPError)" in switched.warning[3].value



def test_radar_page_rescans_only_on_the_button(monkeypatch):
    """After a scan, widget reruns reuse the kept tables, even once the 6-hour cache has expired or the live scan
    window opens: only the button reads prices (each scan costs ~500 Upstox requests shared with the collector)."""
    import streamlit as st
    calls = []

    def counted(key):
        """The fixture loader, counting reads."""
        calls.append(key)
        return _loader(key)
    app = _radar_page(monkeypatch, members=MEMBERS, token="test-only", click=True, loader=counted)
    read = len(calls)
    assert read and not app.exception
    st.cache_data.clear()                                    # the 6-hour entry expired
    rerun = app.selectbox[0].select("FORM").run()
    assert not rerun.exception and len(calls) == read and len(rerun.dataframe) == 2
    monkeypatch.setattr(setups, "in_scan_window", lambda now: True)
    window = rerun.run()
    assert not window.exception and len(calls) == read and not window.button
    assert "live scan is running" in window.info[0].value and len(window.dataframe) == 2
    fresh = _radar_page(monkeypatch, members=MEMBERS, token="test-only", click=False, loader=counted)
    assert not fresh.dataframe and len(calls) == read      # a new session shows nothing until its button
    monkeypatch.delenv("UPSTOX_ANALYTICS_TOKEN")
    tokenless = window.run()                                 # token gone: the warning, not the kept tables
    assert not tokenless.exception and "token is not configured" in tokenless.warning[0].value and not tokenless.dataframe


def test_radar_page_never_shows_another_days_tables(monkeypatch):
    """Tables kept from an earlier day are not shown as today's: the page waits for the button."""
    yesterday = {"triggered": [{"symbol": "OLD"}], "forming": [], "failed": [], "stale": [], "market_up": True,
                 "as_of": "2026-12-04"}
    import streamlit as st
    st.cache_data.clear()
    monkeypatch.setattr(nse_industry, "members", lambda path=None: MEMBERS)
    monkeypatch.setattr(setups, "in_scan_window", lambda now: False)
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "test-only")
    monkeypatch.setenv("QUANT_ALLOW_INSECURE_LOCAL", "1")
    app = AppTest.from_file(str(PAGE), default_timeout=30)
    app.secrets["APP_ENV"] = "development"
    app.secrets["APP_AUTH_MODE"] = "disabled"
    app.session_state["radar"] = ("2000-01-03", yesterday)
    app.run()
    assert not app.exception and not app.dataframe and not app.metric and app.button and "2026-12-04. Scan again" in app.info[0].value

def test_radar_page_shows_nifty_below_its_average(monkeypatch):
    """The NIFTY metric reads NIFTY's own bars up to its last session: a falling NIFTY shows No."""
    def falling(key):
        """The fixture loader with NIFTY below its 200-day average."""
        return _nifty(_loader(key).index, rising=False) if key == NIFTY_KEY else _loader(key)
    app = _radar_page(monkeypatch, members=MEMBERS, token="test-only", click=True, loader=falling)
    assert not app.exception and app.metric[0].value == "No"


def test_radar_page_refuses_stale_nifty(monkeypatch):
    """NIFTY's bars stale or unreadable: an error, no tables, no metric."""
    def stale(load, today):
        """momentum_list._sessions refusing old bars."""
        raise RuntimeError("NIFTY bars end 2021-02-05")
    app = _radar_page(monkeypatch, members=MEMBERS, token="test-only", click=True, nifty_sessions=stale)
    assert not app.exception and "stale (RuntimeError)" in app.error[0].value
    assert not app.dataframe and not app.metric



def test_radar_page_failed_rescan_drops_the_kept_tables(monkeypatch):
    """A good scan, then a rescan that fails: the error stands and a later rerun shows no older tables."""
    import streamlit as st
    app = _radar_page(monkeypatch, members=MEMBERS, token="test-only", click=True)
    assert len(app.dataframe) == 3
    st.cache_data.clear()

    def stale(load, today):
        """NIFTY's bars refused on the rescan."""
        raise RuntimeError("NIFTY bars end 2021-02-05")
    monkeypatch.setattr(paper, "nifty_sessions", stale)
    failed = app.button[0].click().run()
    assert "stale (RuntimeError)" in failed.error[0].value and not failed.dataframe
    later = failed.run()
    assert not later.exception and not later.dataframe and not later.metric


NOW = dt.datetime(2026, 12, 6, 6, 0, tzinfo=dt.timezone.utc)
NEWS = {"FIRE": {"items": [{"time": NOW, "title": "Q2 profit up", "source": "X", "link": "", "tag": "RESULTS"}],
                 "flags": ["RECENT_RESULTS"],
                 "sentiment": {"status": "LOW_COVERAGE", "score": 0.5, "label": "POSITIVE", "used": 1}}}
RSS = """<?xml version="1.0"?><rss version="2.0"><channel>
<item><title>Acme Q2 profit jumps 30% - Paper</title><source>Paper</source><link>l1</link><pubDate>Sat, 05 Dec 2026 10:00:00 GMT</pubDate></item>
<item><title>Acme Q2 profit jumps 30% - Wire</title><source>Wire</source><link>l2</link><pubDate>Sat, 05 Dec 2026 09:00:00 GMT</pubDate></item>
<item><title>SEBI order on Acme - Wire</title><source>Wire</source><link>l3</link><pubDate>Mon, 30 Nov 2026 09:00:00 GMT</pubDate></item>
<item><title>Acme opens new plant - Wire</title><source>Wire</source><link>l4</link><pubDate>Tue, 01 Sep 2026 09:00:00 GMT</pubDate></item>
<item><title>No date - Wire</title><source>Wire</source><link>l5</link><pubDate>bad</pubDate></item>
</channel></rss>"""


def test_news_parse_tags_dedupes_and_flags():
    """Source suffix stripped, near-duplicates and old or undated items dropped, newest first; a results
    headline inside 3 days flags, a policy one outside 3 days does not."""
    items = company_news.parse(RSS, NOW)
    assert [i["title"] for i in items] == ["Acme Q2 profit jumps 30%", "SEBI order on Acme"]
    assert [i["tag"] for i in items] == ["RESULTS", "POLICY"]
    assert company_news.flags(items, NOW) == ["RECENT_RESULTS"]
    with pytest.raises(ValueError):
        company_news.parse("<html><body>blocked</body></html>", NOW)


def test_news_url_uses_the_short_name_or_symbol():
    """Suffixes like Limited are dropped from the quoted name; the symbol is an alternative."""
    link = company_news.url("Acme Limited", "ACME")
    assert "%22Acme%22%20OR%20ACME%20when%3A30d" in link and link.startswith("https://news.google.com/rss/search?q=")


@pytest.mark.parametrize("company, short", [
    ("Power Grid Corporation of India Limited", "Power Grid Corporation of India"),
    ("Container Corporation of India Ltd.", "Container Corporation of India"),
    ("Reliance Industries Limited", "Reliance Industries"),
    ("Life Insurance Corporation of India", "Life Insurance Corporation of India"),
    ("Limited Brands Co Ltd", "Limited Brands Co"),
    ("", "SYM"),
])
def test_news_query_keeps_the_name_headlines_use(company, short):
    """Only a trailing Ltd / Limited is dropped: "Corporation" and "Industries" stay in the quoted name."""
    import urllib.parse
    query = urllib.parse.unquote(company_news.url(company, "SYM").split("q=")[1].split("&")[0])
    assert query == f'"{short}" OR SYM when:30d'


class _NewsResponse:
    """A requests-like response with fixed text and status."""

    def __init__(self, text, status=200):
        """Body as bytes (text is UTF-8 encoded), the HTTP status, and whether close() was called."""
        self.content, self.status, self.closed = (text.encode("utf-8") if isinstance(text, str) else text), status, False

    def raise_for_status(self):
        """Raise like requests does on a non-200 status."""
        if self.status != 200:
            raise RuntimeError(f"HTTP {self.status}")

    def iter_content(self, size):
        """The body in `size` chunks, as a streamed requests response yields it."""
        return (self.content[i:i + size] for i in range(0, len(self.content), size))

    def close(self):
        self.closed = True


class _NewsClient:
    """A requests-like session returning one response."""

    def __init__(self, response):
        self.response = response

    def get(self, link, timeout, stream=False):
        """The fixed response; the feed must be requested streamed."""
        assert stream, "the feed must be streamed so its size can be capped"
        return self.response


def test_headlines_fail_closed():
    """A good feed gives items and flags; an HTTP error or a block page is 'unavailable', never 'no flag'."""
    ok = company_news.headlines(_NewsClient(_NewsResponse(RSS)), "Acme Ltd", "ACME", NOW)
    assert ok["flags"] == ["RECENT_RESULTS"] and len(ok["items"]) == 2
    assert company_news.headlines(_NewsClient(_NewsResponse("", 503)), "Acme", "ACME", NOW) == {"unavailable": "RuntimeError"}
    assert "unavailable" in company_news.headlines(_NewsClient(_NewsResponse("<html/>")), "Acme", "ACME", NOW)


def test_headlines_refuse_a_dtd_and_an_oversized_feed_and_always_close():
    """A feed with a DTD (entity expansion) or over MAX_BYTES is 'unavailable'; the response is closed either way."""
    dtd = _NewsResponse('<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "b">]>' + RSS.split("?>", 1)[1])
    assert company_news.headlines(_NewsClient(dtd), "Acme", "ACME", NOW) == {"unavailable": "ValueError"} and dtd.closed
    utf16 = _NewsResponse('<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE r [<!ENTITY a "b">]><rss/>'.encode("utf-16"))
    assert company_news.headlines(_NewsClient(utf16), "Acme", "ACME", NOW) == {"unavailable": "ValueError"}
    big = _NewsResponse(RSS.encode("utf-8") + b" " * 2_000_000)      # a 2 MB+ body is never a feed
    assert company_news.headlines(_NewsClient(big), "Acme", "ACME", NOW) == {"unavailable": "ValueError"} and big.closed
    exact = _NewsResponse(RSS.encode("utf-8").ljust(company_news.MAX_BYTES))   # at the cap: still a feed
    assert len(company_news.headlines(_NewsClient(exact), "Acme", "ACME", NOW)["items"]) == 2 and exact.closed
    failed = _NewsResponse("", 503)
    company_news.headlines(_NewsClient(failed), "Acme", "ACME", NOW)
    assert failed.closed
