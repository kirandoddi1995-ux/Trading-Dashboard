"""The menu (every page once, only after the sign-in), the landing on Home, and the home page itself with invented data."""
import ast
import datetime as dt
import tomllib
from pathlib import Path

import pytest

import ai_view
import app_menu
from test_market_home_page import FAKE_URL, FakeRepo

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "pages" / "Home.py"
QUOTES = {"NIFTY 50": {"last": 25000.0, "prev_close": 24900.0, "change_pct": 0.4}, "SENSEX": {"unavailable": "no usable price"}}


class Recorder:
    """A stand-in for Streamlit: session state, a sidebar that keeps its links, and the page that was opened."""

    def __init__(self, broken=()):
        """`broken`: pages without a link."""
        self.session_state, self.sidebar, self.links, self.broken, self.opened, self.said, self.found = {}, self, [], broken, None, [], None

    def page_link(self, page, **kw):
        """Keep or refuse the link."""
        if page in self.broken:
            raise KeyError(page)
        self.links.append(page)

    def switch_page(self, page):
        """Keep the page."""
        self.opened = page

    def info(self, text):
        """Keep the line."""
        self.said.append(text)

    def caption(self, text):
        """Nothing."""

    def divider(self):
        """Nothing."""

    def text_input(self, label, **kw):
        """Keep the question box."""
        self.question = kw

    def selectbox(self, label, options, **kw):
        """Keep the search box."""
        self.found = (options, kw)


def test_every_page_is_in_the_menu_once():
    """A page added later must be put into the menu: the automatic list is switched off."""
    listed = [page for _, links in app_menu.GROUPS for page, _, _ in links]
    assert sorted(listed) == sorted([*(f"pages/{p.name}" for p in (ROOT / "pages").glob("*.py")), "app.py"])
    config = tomllib.loads((ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8"))
    assert config["client"]["showSidebarNavigation"] is False and config["theme"]["base"] == "dark"


def test_a_broken_link_takes_nothing_else_down():
    """One page that does not resolve is left out, the others stay."""
    st = Recorder(broken=("pages/Reasons.py",))
    app_menu.show(st)
    assert "pages/Reasons.py" not in st.links and st.links[0] == app_menu.HOME and len(st.links) == sum(len(x) for _, x in app_menu.GROUPS) - 1


def test_only_the_first_opening_of_the_main_file_goes_home(monkeypatch):
    """After the sign-in: home. After any page was shown, when a part of the main file was asked for, or when it is only imported: stay."""
    st = Recorder()
    monkeypatch.setattr("streamlit.runtime.exists", lambda: False)
    assert not app_menu.first_visit(st.session_state)
    monkeypatch.setattr("streamlit.runtime.exists", lambda: True)
    assert app_menu.first_visit(st.session_state) and not app_menu.first_visit({"primary_section": "Settings"})
    app_menu.show(st)
    assert not app_menu.first_visit(st.session_state)
    text = (ROOT / "app.py").read_text(encoding="utf-8")
    assert text.index("app_menu.first_visit(") < text.index("AUTHENTICATED_USER = require_streamlit_auth(st)") < text.index("st.switch_page(app_menu.HOME)") < text.index("\n_ensure_cache_schema()\n")


def test_the_search_box_opens_a_stock_once():
    """Every NIFTY 500 stock by name. Using it empties the box and opens the company tab; the next run opens nothing."""
    st = Recorder()
    app_menu.show(st)
    options, kw = st.found
    assert len(options) == 500 and kw["format_func"]("INFY").startswith("INFY: Infosys") and kw["index"] is None and st.opened is None and st.links[0] == app_menu.HOME
    st.session_state[app_menu.BOX] = "INFY"
    kw["on_change"](*kw["args"])
    assert st.session_state[app_menu.BOX] is None
    app_menu.show(st)
    assert st.opened == app_menu.COMPANIES and st.session_state["company_stock"] == "INFY" and st.session_state["fundamentals_tab"] == "One company"
    st.opened = None
    app_menu.show(st)
    assert st.opened is None


def test_the_question_box_opens_the_helper_once():
    """From every page. Using it empties the box and hands the question over; the next run opens nothing; an empty one opens nothing."""
    st = Recorder()
    app_menu.show(st)
    st.session_state[app_menu.QUESTION] = "what matters today?"
    st.question["on_change"](*st.question["args"])
    assert st.session_state[app_menu.QUESTION] == ""
    app_menu.show(st)
    assert st.opened == app_menu.HELPER and st.session_state[app_menu.ASKED] == "what matters today?"
    st.opened = None
    app_menu.show(st)
    st.session_state[app_menu.QUESTION] = "  "
    st.question["on_change"](*st.question["args"])
    app_menu.show(st)
    assert st.opened is None


def test_the_menu_stands_without_the_stock_list(monkeypatch):
    """The list cannot be read or is empty: no box, every link."""
    def broken():
        """No file."""
        raise OSError("no file")
    for members in (broken, dict):
        monkeypatch.setattr("nse_industry.members", members)
        st = Recorder()
        app_menu.show(st)
        assert st.found is None and len(st.links) == sum(len(x) for _, x in app_menu.GROUPS)


def test_a_choice_is_handed_over_or_forgotten():
    """The stock chosen on Home arrives; one the page has no figures for is dropped, and that is said."""
    st = Recorder()
    app_menu.go(st, "pages/Fundamentals.py", company_stock="INFY", fundamentals_tab="One company")
    app_menu.arrive(st, "company_stock", ["INFY", "TCS"])
    assert st.opened == "pages/Fundamentals.py" and st.session_state["company_stock"] == "INFY" and not st.said
    app_menu.arrive(st, "company_stock", ["TCS"])
    assert "company_stock" not in st.session_state and st.said and st.session_state["fundamentals_tab"] == "One company"


def test_the_tabs_and_views_named_on_home_exist():
    """Every tab and view a button of Home opens is spelled as on its page."""
    names = {n.id: ast.literal_eval(v) for node in ast.parse(PAGE.read_text(encoding="utf-8")).body if isinstance(node, ast.Assign) for n, v in [(node.targets[0], node.value)] if getattr(n, "id", "") == "MORE"}
    main, companies = (ROOT / "app.py").read_text(encoding="utf-8"), (ROOT / "pages" / "Fundamentals.py").read_text(encoding="utf-8")
    sections = next(ast.literal_eval(n.value) for n in ast.walk(ast.parse(main)) if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "_section_pages")
    assert names["MORE"] and all(view in sections[section] for _, section, view in names["MORE"])
    tabs = companies[companies.index("st.tabs(["):companies.index("default=tab_asked")]
    assert all(f'"{tab}"' in tabs for tab in ("My stocks and reasons", "Screen", "One company"))


def home(monkeypatch, auth=True, url=FAKE_URL, token="T", notes=None, held=(), sent=0, fail=False, weak=None, ai=(), market=("", "")):
    """Run the home page; `fail`: neither the notes nor the alerts nor the list of weak stocks can be read."""
    import pandas as pd
    import streamlit as st
    from streamlit.testing.v1 import AppTest
    import equity_positions
    import market_home
    import not_today
    import page_stocks
    import production_repository
    import shortlist_alerts
    st.cache_data.clear()
    st.cache_resource.clear()

    def read(value):
        """The value, or the failure."""
        if fail:
            raise RuntimeError("secret detail")
        return value
    monkeypatch.setattr(production_repository, "ProductionRepository", FakeRepo)
    monkeypatch.setattr(market_home, "fetch_index_strip", lambda t, **kw: {"read_at": 1.0, "quotes": QUOTES})
    monkeypatch.setattr(page_stocks, "members", lambda url: {"INFY": {"name": "Infosys"}, "TCS": {"name": "Tata Consultancy"}})
    monkeypatch.setattr("board_view.front", (lambda *a: read(market)))
    monkeypatch.setattr(not_today, "newest", lambda repo: read(weak))
    monkeypatch.setattr(ai_view, "read_said", lambda repo: read(list(ai)))
    monkeypatch.setattr(equity_positions, "owner_of", lambda key: "me")
    monkeypatch.setattr(equity_positions.PositionRepository, "notes", lambda self, owner: read(notes or {}))
    monkeypatch.setattr(equity_positions.PositionRepository, "list_open", lambda self, owner: [{"ticker": s} for s in held])
    monkeypatch.setattr(shortlist_alerts, "read_page", lambda repo, day: read((pd.DataFrame({"stock": ["X"] * sent}), None)))
    for name, value in (("DATABASE_URL", url), ("UPSTOX_ANALYTICS_TOKEN", ""), ("UPSTOX_TOKEN", token), ("QUANT_ALLOW_INSECURE_LOCAL", "1" if auth else "")):
        monkeypatch.setenv(name, value) if value else monkeypatch.delenv(name, raising=False)
    app = AppTest.from_file(str(PAGE), default_timeout=60)
    app.secrets["APP_ENV"], app.secrets["APP_AUTH_MODE"] = ("development", "disabled") if auth else ("production", "oidc")
    return app.run()


def words(out):
    """All plain text of the page."""
    return "\n".join(m.value for m in out.markdown)


def test_home_signs_in_first_and_writes_nothing(monkeypatch):
    """The gate comes before anything is read; no order and no database write in the page."""
    text = PAGE.read_text(encoding="utf-8")
    body = [n for n in ast.parse(text).body if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
    assert ast.unparse(body[0]) == "import streamlit as st" and ast.unparse(body[1]).startswith("st.set_page_config(") and ast.unparse(body[3]) == "require_streamlit_auth(st)"
    assert all(bad not in text for bad in ("import app\n", "place_order", "order/place", "import requests", "INSERT", "UPDATE ", "DELETE"))
    out = home(monkeypatch, auth=False)
    assert not out.exception and not out.title and not out.button


def test_home_shows_prices_and_that_nothing_waits(monkeypatch):
    """Index values in full, a missing one as n/a, and a calm line when there is nothing to do."""
    monkeypatch.setattr("safety_filter.expiry_note", lambda day: "")
    monkeypatch.setattr("safety_filter.index_note", lambda day: "")
    out = home(monkeypatch)
    assert not out.exception and out.title[0].value.startswith("Good ") and {m.label: m.value for m in out.metric} == {"NIFTY 50": "25,000.00", "SENSEX": "n/a"}
    assert "Nothing waits for you" in words(out) and any("have passed their tests" in c.value for c in out.caption)


def test_home_shows_the_market_in_boxes(monkeypatch):
    """The boxes and when they were read; a fault takes nothing else down and shows no detail; its buttons open the bigger pages."""
    opened = []
    monkeypatch.setattr(app_menu, "go", lambda st, page, **kw: opened.append((page, kw)))
    out = home(monkeypatch, market=("<div>BOXES</div>", "Read at 11:00 IST."))
    assert not out.exception and any("BOXES" in h.proto.body for h in out.get("html")) and any(c.value == "Read at 11:00 IST." for c in out.caption)
    out.button(key="market_Every stock on one line").click().run()
    out.button(key="market_Where the money goes").click().run()
    assert opened == [("pages/Live_Board.py", {"board_view": "Prices"}), ("pages/Live_Board.py", {"board_view": "Where the money goes"})]
    out = home(monkeypatch, fail=True)
    assert not out.exception and any("The market could not be shown just now (RuntimeError)." == c.value for c in out.caption)
    assert not any("market_" in (b.key or "") for b in home(monkeypatch, url="").button)


def test_home_lists_what_waits(monkeypatch):
    """A note that is due, a stock held without a reason, today's alerts."""
    past, later = dt.date(2020, 1, 1), dt.date(2099, 1, 1)
    text = words(home(monkeypatch, notes={"TCS": [{"look_again": past}], "INFY": [{"look_again": later}]}, held=("INFY", "ABB"), sent=2))
    assert "**Look again:** TCS." in text and "**No reason written yet:** ABB" in text and "**Phone alerts today:** 2" in text and "Nothing waits" not in text


def test_a_failed_read_is_said_and_never_looks_like_nothing(monkeypatch):
    """Not 'nothing waits' when it could not be read; no detail of the fault is shown."""
    monkeypatch.setattr("safety_filter.expiry_note", lambda day: "")
    monkeypatch.setattr("safety_filter.index_note", lambda day: "")
    out = home(monkeypatch, fail=True)
    assert not out.exception and "Could not be read just now: your notes and today's alerts." in words(out) and "Nothing waits" not in words(out) and "secret detail" not in words(out)
    assert any("not configured" in i.value for i in home(monkeypatch, url="").info)


@pytest.mark.parametrize("label,page,places", [("Chart", "pages/Technical_Analysis.py", {"chart_stock": "INFY"}), ("Company", "pages/Fundamentals.py", {"company_stock": "INFY", "fundamentals_tab": "One company"}),
                                               ("My note", "pages/Fundamentals.py", {"note_company": "INFY", "fundamentals_tab": "My stocks and reasons"})])
def test_a_stock_opens_where_it_was_asked_for(monkeypatch, label, page, places):
    """No stock: the buttons rest. A stock: each opens its page with the stock chosen."""
    opened = []
    monkeypatch.setattr(app_menu, "go", lambda st, page, **kw: opened.append((page, kw)))
    out = home(monkeypatch)
    assert next(b for b in out.button if b.label == label).disabled
    out = out.selectbox(key="home_stock").select("INFY").run()
    next(b for b in out.button if b.label == label).click().run()
    assert opened == [(page, places)]


def test_doors_and_segments_open(monkeypatch):
    """A card opens its page, a segment the part of the main file."""
    opened = []
    monkeypatch.setattr(app_menu, "go", lambda st, page, **kw: opened.append((page, kw)))
    out = home(monkeypatch)
    out.button(key="door_How many shares?").click().run()
    out.button(key="more_Commodities").click().run()
    assert opened[0] == ("pages/Risk_Management.py", {}) and opened[-1] == ("app.py", {"primary_section": "Research", "subpage_Research": "Commodities (MCX)"})


def test_home_names_whom_the_ai_named(monkeypatch):
    """The surest first, weak guesses not at all, at most eight; an old morning is not shown as new; a failed read is said; the door leads to its page."""
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).date()
    said = lambda s, call, sure: {"symbol": s, "call": call, "strength": sure, "why": "x"}
    members = [said("AAA", "up", 3), said("BBB", "up", 5), said("CCC", "up", 2), said("DDD", "down", 4), said("EEE", "none", 1)]
    text = lambda out: " ".join(m.value for m in out.markdown)
    out = home(monkeypatch, ai=[{"list_date": today - dt.timedelta(days=1), "members": members}])
    assert not out.exception and "5 companies." in text(out) and ":green-badge[BBB] :green-badge[AAA]" in text(out) and ":orange-badge[DDD]" in text(out) and "CCC" not in text(out) and any("UNPROVEN guesses" in c.value for c in out.caption)
    many = [said(f"S{i}", "up", 3) for i in range(10)]
    assert " and 2 more" in text(home(monkeypatch, ai=[{"list_date": today, "members": many}]))
    assert "no clear view" in text(home(monkeypatch, ai=[{"list_date": today, "members": members[-1:]}]))
    assert "Nothing new is stored" in text(home(monkeypatch, ai=[{"list_date": today - dt.timedelta(days=6), "members": members}])) and "Nothing new is stored" in text(home(monkeypatch))
    out = home(monkeypatch, fail=True)
    assert not out.exception and sum("Could not be read just now (" in c.value for c in out.caption) == 2


def test_home_names_the_stocks_that_may_be_weak(monkeypatch):
    """A list whose session is still ahead: its ten names and that it is unproven. One that is over, none at all, or a failed read: no name, and it is said."""
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).date()
    ten = [{"symbol": s} for s in ("ZEEL", "INFY")]
    out = home(monkeypatch, weak=(today, ten))
    assert not out.exception and ":orange-badge[INFY] :orange-badge[ZEEL]" in words(out) and any("UNPROVEN" in c.value for c in out.caption)
    out = home(monkeypatch, weak=(today - dt.timedelta(days=20), ten))
    assert "orange-badge" not in words(out) and "The last list was for" in words(out)
    assert "The first list comes" in words(home(monkeypatch))
    out = home(monkeypatch, fail=True)
    assert not out.exception and any("Could not be read just now (RuntimeError)" in c.value for c in out.caption) and "secret detail" not in str([c.value for c in out.caption])
    assert not any("may be weak" in s.value for s in home(monkeypatch, url="").subheader)


def test_a_box_where_nothing_is_chosen_yet_is_no_unknown_stock():
    """None is left alone without a word; a stock that is not offered is dropped with one."""
    said = []
    st = type("St", (), {"session_state": {"a": None, "b": "OLD", "c": "AAA"}, "info": staticmethod(said.append)})
    for key in ("a", "b", "c", "d"):
        app_menu.arrive(st, key, ["AAA"])
    assert st.session_state == {"a": None, "c": "AAA"} and len(said) == 1
