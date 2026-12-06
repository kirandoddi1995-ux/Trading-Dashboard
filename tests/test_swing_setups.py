"""swing_setups (VCP rules, radar state) and swing_setup_replay (pre-registered replay) on synthetic bars."""
import ast
import datetime as dt
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

import company_news
import intraday_drift
import momentum_paper as paper
import nse_industry
import stage2_rule_replay as s2
import swing_setup_replay as replay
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


def test_replay_gate_and_outcome():
    """Rising NIFTY: both variants take the Buy and hit the target. Falling NIFTY: only the ungated one."""
    bars = _bars(after=[1.0 + 0.01 * k for k in range(1, 60)])
    up = replay.replay_stock("TEST", bars, _nifty(bars.index, rising=True))
    buys = [r for r in up if r["variant"] in replay.VARIANTS]
    assert sorted(r["variant"] for r in buys) == sorted(replay.VARIANTS)
    assert all(r["reason"] == "TARGET" and r["day"] == str(bars.index[RISE + BASE + 1].date()) for r in buys)
    assert any(r["variant"] == replay.BASELINE for r in up)
    down = replay.replay_stock("TEST", bars, _nifty(bars.index, rising=False))
    assert [r["variant"] for r in down if r["variant"] in replay.VARIANTS] == [replay.UNGATED]


def test_holding_window_takes_the_requested_horizon():
    """stage2's window helpers accept the 40-session horizon and keep their own default otherwise."""
    bars = _bars(after=[1.0] * 60)
    nifty = _nifty(bars.index)
    window, _ = s2.holding_window(bars, RISE, nifty, 40)
    assert len(window) == 40
    assert len(s2.holding_window(bars, RISE, nifty)[0]) == s2.HORIZON


def _row(variant, day, gross, nifty=0.0, reason="TARGET"):
    """A replay row as replay_stock writes it."""
    return {"ticker": "T", "variant": variant, "day": day, "gross_pct": gross, "nifty_pct": nifty,
            "reason": reason, "sessions": 10, "risk_pct": 5.0}


def test_verdict_needs_every_check_and_an_incomplete_run_is_blind():
    """30 good Buys spread over years beat a flat baseline: SHOW_KIRAN; too few: NOT_SHOWN; incomplete: counts only."""
    rows = [_row(replay.GATED, f"{2019 + k % 6}-03-01", 4.0) for k in range(30)]
    rows += [_row(replay.UNGATED, f"{2019 + k % 6}-03-01", 2.0) for k in range(10)]
    rows += [_row(replay.BASELINE, "2020-01-01", 0.5, reason="TIME") for _ in range(50)]
    report = replay.summarise(rows, complete=True)
    assert report["variants"][replay.GATED]["verdict"] == "SHOW_KIRAN"
    assert report["variants"][replay.UNGATED]["verdict"] == "NOT_SHOWN"
    assert not report["variants"][replay.UNGATED]["checks"]["min_buys"]
    assert report["gate_effect_excess_60bp"] == pytest.approx(2.0)
    blind = replay.summarise(rows, complete=False)
    assert blind["variants"][replay.GATED] == {"buys": 30} and "baseline_excess_60bp" not in blind


@pytest.mark.parametrize("check, change, baseline_gross", [
    ("net_100bp_positive", lambda r: {**r, "gross_pct": 0.9, "nifty_pct": -0.5}, 1.0),      # net at 100 bp -0.1
    ("excess_60bp_positive", lambda r: {**r, "gross_pct": 4.0, "nifty_pct": 3.3 if r["day"] < "2022" else 3.9},
     0.0),                                                                             # +0.1 x3 / -0.5 x3 years
    ("beats_baseline_60bp", lambda r: {**r, "gross_pct": 1.5, "nifty_pct": 0.6}, 1.0),    # 0.3 < baseline 0.4
    ("half_years_positive", lambda r: {**r, "nifty_pct": 3.5} if r["day"] < "2023" else r, 1.0),   # 4 of 6 years < 0
])
def test_verdict_each_failing_check_alone_withholds_it(check, change, baseline_gross):
    """Each pre-registered check, failing while every other holds, turns SHOW_KIRAN into NOT_SHOWN."""
    good = [_row(replay.GATED, f"{2019 + k % 6}-03-01", 4.0) for k in range(30)]
    baseline = [_row(replay.BASELINE, "2020-01-01", baseline_gross, reason="TIME") for _ in range(50)]
    gated = replay.summarise([change(r) for r in good] + baseline, complete=True)["variants"][replay.GATED]
    assert gated["verdict"] == "NOT_SHOWN" and [k for k, ok in gated["checks"].items() if not ok] == [check]
    assert replay.summarise(good + baseline, complete=True)["variants"][replay.GATED]["verdict"] == "SHOW_KIRAN"


def test_half_years_fails_without_a_year_of_five_buys():
    """30 good Buys, but no calendar year with 5 or more: check 4 fails (v1.1)."""
    rows = [_row(replay.GATED, f"{1990 + k}-03-01", 4.0) for k in range(30)]
    rows += [_row(replay.BASELINE, "2020-01-01", 0.5, reason="TIME") for _ in range(50)]
    checks = replay.summarise(rows, complete=True)["variants"][replay.GATED]["checks"]
    assert not checks["half_years_positive"] and all(v for k, v in checks.items() if k != "half_years_positive")


def test_a_second_signal_inside_an_open_trade_is_not_a_buy(monkeypatch):
    """Buys never overlap per stock and variant: a signal while a trade is open (up to its exit session) is
    skipped; one entering the session after the exit is a new Buy."""
    bars = _bars(after=[1.0] * 120)
    signal = pd.Series(False, index=bars.index)
    signal.iloc[[RISE + BASE, RISE + BASE + 5]] = True     # the second fires 5 sessions into the first trade
    features = setups.features(bars).assign(signal=signal)
    monkeypatch.setattr(setups, "features", lambda b: features)
    buys = [r for r in replay.replay_stock("T", bars, _nifty(bars.index)) if r["variant"] in replay.VARIANTS]
    assert sorted(r["variant"] for r in buys) == sorted(replay.VARIANTS)
    first = s2.outcome(bars, RISE + BASE + 1, *setups.levels(float(bars["Open"].iloc[RISE + BASE + 1]),
                                                             float(features["stop"].iloc[RISE + BASE])),
                       _nifty(bars.index), setups.HORIZON)
    signal.iloc[RISE + BASE + 5] = False
    signal.iloc[first["exit_index"] - 1] = True             # its entry open is the first trade's exit session
    features = features.assign(signal=signal)
    buys = [r for r in replay.replay_stock("T", bars, _nifty(bars.index)) if r["variant"] in replay.VARIANTS]
    assert len(buys) == 2
    signal.iloc[first["exit_index"]] = True                 # entry the session after the exit: a new Buy
    features = features.assign(signal=signal)
    assert len([r for r in replay.replay_stock("T", bars, _nifty(bars.index)) if r["variant"] in replay.VARIANTS]) == 4


@pytest.mark.parametrize("at_stop", [False, True])
def test_an_invalid_entry_is_counted_not_traded(monkeypatch, at_stop):
    """A gap down to or through the stop is not traded but is counted by reason in the report (v1.1)."""
    bars = _bars()
    stop = float(setups.features(bars)["stop"].iloc[RISE + BASE])
    bars.loc[bars.index[RISE + BASE + 1], ["Open", "Low"]] = stop if at_stop else 1.0
    rows = replay.replay_stock("T", bars, _nifty(bars.index))
    assert not [r for r in rows if r["variant"] in replay.VARIANTS]
    assert replay.summarise(rows, complete=True)["skipped_entries"] == {"OPEN_AT_OR_BELOW_STOP": 1}
    assert replay.summarise(rows, complete=False)["skipped_entries"] == {"OPEN_AT_OR_BELOW_STOP": 1}


def test_problems_flag_missing_shards_mixed_data_and_failures():
    """A complete set has no problems; a missing shard, mixed as_of or >2% failures are named."""
    head = {"version": replay.VERSION, "shards": 2, "universe_sha256": "x", "universe_size": 100, "as_of": "2026-12-04",
            "days": 3000}
    assert replay.problems([{**head, "shard": 0}, {**head, "shard": 1}], failed=2) == []
    assert replay.problems([{**head, "shard": 0}], failed=0)
    assert replay.problems([{**head, "shard": 0}, {**head, "shard": 1, "as_of": "2026-12-05"}], failed=0)
    assert replay.problems([{**head, "shard": 0}, {**head, "shard": 1}], failed=3)


def test_run_shard_and_summarise_files(tmp_path, monkeypatch, capsys):
    """A shard replays its members from the members file; summarise merges shards into one report."""
    bars = _bars(after=[1.0 + 0.01 * k for k in range(1, 60)])
    data = {s2.NIFTY_KEY: _nifty(bars.index), "NSE_EQ|INE000000011": bars}
    monkeypatch.setattr(s2, "load_bars", lambda client, token, key, **kw: data[key])
    members = [["AAA", "NSE_EQ|INE000000011"], ["BBB", "NSE_EQ|INE000000022"]]
    listing = tmp_path / "members.json"
    listing.write_text(json.dumps({"universe": "nifty500", "members": members, "as_of": "2026-12-04",
                                   "sha256": s2.universe_digest([tuple(m) for m in members])}))
    shard0, shard1 = tmp_path / "s0.json", tmp_path / "s1.json"
    assert replay.run_shard(None, "t", shard=0, shards=2, members_file=listing, days=3000, out=shard0)["failed"] == 0
    assert replay.run_shard(None, "t", shard=1, shards=2, members_file=listing, days=3000, out=shard1)["failed"] == 1
    out = tmp_path / "report.json"
    assert replay.main(["summarise", str(shard0), str(shard1), "--out", str(out)]) == 0
    report = json.loads(out.read_text())
    assert report["fetch_failures"] == 1 and report["problems"] and not report["complete"]   # 1 of 2 failed: blind
    capsys.readouterr()


def test_run_command_needs_the_token(monkeypatch, tmp_path):
    """`run` refuses without UPSTOX_ANALYTICS_TOKEN and passes its arguments through with it."""
    monkeypatch.delenv("UPSTOX_ANALYTICS_TOKEN", raising=False)
    args = ["run", "--shard", "0", "--shards", "1", "--members-file", str(tmp_path / "m.json"), "--out", str(tmp_path / "o.json")]
    assert replay.main(args) == 2
    seen = {}
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "t")
    monkeypatch.setattr(replay, "run_shard", lambda client, token, **kw: seen.update(kw) or {"rows": 0})
    assert replay.main(args) == 0 and seen["shard"] == 0 and seen["days"] == s2.PERIODS["recent"]["days"]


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
    """Weekdays 09:55-10:40 and 14:25-15:10 IST are closed; weekends and other times are open."""
    ist = dt.timezone(dt.timedelta(hours=5, minutes=30))
    assert setups.in_scan_window(dt.datetime(2026, 12, 7, 10, 7, tzinfo=ist))
    assert not setups.in_scan_window(dt.datetime(2026, 12, 7, 11, 0, tzinfo=ist))
    assert not setups.in_scan_window(dt.datetime(2026, 12, 6, 10, 7, tzinfo=ist))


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
    assert "GONE (RuntimeError)" in scanned.warning[1].value and "NONE" in scanned.warning[0].value
    assert any(str(_bars().index[RISE + BASE].date()) in c.value for c in scanned.caption)
    # headlines for the first pick (FIRE): its flag and table; the tables survive the selectbox rerun
    assert scanned.selectbox[0].options == ["FIRE", "FORM"]
    assert scanned.warning[2].value == "Flags: RECENT_RESULTS" and "Q2 profit up" in scanned.dataframe[2].value.to_string()
    switched = scanned.selectbox[0].select("FORM").run()
    assert not switched.exception and len(switched.dataframe) == 2
    assert "Headlines are unavailable right now (HTTPError)" in switched.warning[2].value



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


NOW = dt.datetime(2026, 12, 6, 6, 0, tzinfo=dt.timezone.utc)
NEWS = {"FIRE": {"items": [{"time": NOW, "title": "Q2 profit up", "source": "X", "link": "", "tag": "RESULTS"}],
                 "flags": ["RECENT_RESULTS"]}}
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
        self.content, self.status = text.encode("utf-8"), status

    def raise_for_status(self):
        """Raise like requests does on a non-200 status."""
        if self.status != 200:
            raise RuntimeError(f"HTTP {self.status}")


class _NewsClient:
    """A requests-like session returning one response."""

    def __init__(self, response):
        self.response = response

    def get(self, link, timeout):
        return self.response


def test_headlines_fail_closed():
    """A good feed gives items and flags; an HTTP error or a block page is 'unavailable', never 'no flag'."""
    ok = company_news.headlines(_NewsClient(_NewsResponse(RSS)), "Acme Ltd", "ACME", NOW)
    assert ok["flags"] == ["RECENT_RESULTS"] and len(ok["items"]) == 2
    assert company_news.headlines(_NewsClient(_NewsResponse("", 503)), "Acme", "ACME", NOW) == {"unavailable": "RuntimeError"}
    assert "unavailable" in company_news.headlines(_NewsClient(_NewsResponse("<html/>")), "Acme", "ACME", NOW)


# --- intraday drift --------------------------------------------------------------------------------------------


def _days(rows, start="2023-01-02"):
    """Daily bars from (open, close) pairs on consecutive business days."""
    index = pd.bdate_range(start, periods=len(rows))
    opens, closes = zip(*rows)
    return pd.DataFrame({"Open": opens, "High": [max(r) for r in rows], "Low": [min(r) for r in rows],
                         "Close": closes, "Volume": 1.0}, index=index)


def test_drift_splits_intraday_and_overnight_and_leaves_out_jumps():
    """Day 1 has no previous close; a 50% gap is left out and counted; the rest are summed as ln returns."""
    years = intraday_drift.stock_years(_days([(100, 101), (102, 101), (150, 150), (150, 149)]))
    n, intra, over, skipped = years["2023"]
    assert (n, skipped) == (2, 1)
    assert intra == pytest.approx(np.log(101 / 102) + np.log(149 / 150))
    assert over == pytest.approx(np.log(102 / 101) + np.log(150 / 150))


def test_drift_verdict_needs_every_full_year():
    """Negative intraday below overnight in 2023, 2024 and 2025: CONFIRMED; one year off: NOT_CONFIRMED;
    one full year only: UNDECIDED. The partial current year never decides."""
    bad = {"2023": [100, -0.05, 0.08, 0], "2024": [100, -0.02, 0.01, 0], "2025": [100, -0.01, 0.03, 0],
           "2026": [50, 0.5, -0.5, 0]}
    assert intraday_drift.summarise({"A": bad}, "2026-12-04")["verdict"] == "CONFIRMED"
    report = intraday_drift.summarise({"A": {**bad, "2024": [100, 0.02, 0.01, 0]}}, "2026-12-04")
    assert report["verdict"] == "NOT_CONFIRMED" and report["years"]["2024"]["intraday_bp"] == 2.0
    assert intraday_drift.summarise({"A": bad}, "2024-06-01")["verdict"] == "UNDECIDED"


def test_shards_carry_drift_and_the_report_is_blind_when_incomplete(tmp_path, monkeypatch, capsys):
    """run_shard writes per-stock drift years; a complete summary reports them, an incomplete one only counts."""
    bars = _bars(after=[1.0 + 0.01 * k for k in range(1, 60)])
    monkeypatch.setattr(s2, "load_bars", lambda client, token, key, **kw: _nifty(bars.index) if key == s2.NIFTY_KEY else bars)
    members = [["AAA", "NSE_EQ|INE000000011"]]
    listing = tmp_path / "members.json"
    listing.write_text(json.dumps({"universe": "nifty500", "members": members, "as_of": "2026-12-04",
                                   "sha256": s2.universe_digest([tuple(m) for m in members])}))
    shard = tmp_path / "s0.json"
    replay.run_shard(None, "t", shard=0, shards=1, members_file=listing, days=3000, out=shard)
    assert set(json.loads(shard.read_text())["drift"]["AAA"]) == {"2020", "2021"}
    out = tmp_path / "r.json"
    replay.summarise_files([shard], out)
    assert json.loads(out.read_text())["intraday_drift"]["verdict"] == "UNDECIDED"   # synthetic years end in 2021
    replay.summarise_files([shard, shard], out)   # shard 0 twice: incomplete, blind
    assert json.loads(out.read_text())["intraday_drift"] == {"stocks": 1}
    capsys.readouterr()
