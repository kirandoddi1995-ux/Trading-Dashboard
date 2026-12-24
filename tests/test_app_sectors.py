"""The main app's sectors: NSE's own industry first, and no stock of its core list that no longer trades under that name."""
import ast
from pathlib import Path

import nse_industry

TREE = ast.parse((Path(__file__).resolve().parents[1] / "app.py").read_text(encoding="utf-8"))
WANTED = {"NSE_SECTOR_MAP", "LIQUID_CORE_TICKERS", "get_ticker_sector", "get_sector_bucket"}


def app():
    """The app's lists and the two functions, without running the page."""
    nodes = [n for n in TREE.body if getattr(n, "name", None) in WANTED or (isinstance(n, ast.Assign) and getattr(n.targets[0], "id", None) in WANTED)]
    scope = {"nse_industry": nse_industry}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "app.py", "exec"), scope)
    return scope


def test_every_nifty_500_stock_has_its_official_industry():
    """411 of them were 'Unclassified', so the exposure warning put unrelated companies into one sector."""
    scope, members = app(), nse_industry.members()
    assert len(members) >= nse_industry.MIN_MEMBERS
    assert all(scope["get_ticker_sector"](s) == scope["get_sector_bucket"](s) == row["industry"] for s, row in members.items())
    assert scope["get_ticker_sector"](" kaynes ".strip()) == "Capital Goods"


def test_other_stocks_keep_the_short_map_or_say_unclassified(monkeypatch):
    """Without NSE's list the app's own labels stay."""
    scope = app()
    assert scope["get_ticker_sector"]("NOT_A_STOCK") == scope["get_sector_bucket"](None) == "Unclassified"
    monkeypatch.setattr(nse_industry, "industry", lambda symbol: None)
    assert scope["get_ticker_sector"]("tcs") == "Information Technology" and scope["get_ticker_sector"]("KAYNES") == "Unclassified"


def test_the_core_list_holds_only_stocks_that_still_trade_under_that_name():
    """Tata Motors, LTIMindtree and ICICI Prudential Life were renamed and silently fell out of the breadth and sector tables."""
    core = app()["LIQUID_CORE_TICKERS"]
    assert sorted(set(core) - set(nse_industry.members())) == [] and len(core) == len(set(core)) == 97
