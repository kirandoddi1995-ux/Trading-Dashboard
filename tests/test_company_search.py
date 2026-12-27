"""Companies found by words: what a question asks for, the table it is held against, and what is said about figures nobody knows."""
import datetime as dt

import pandas as pd
import pytest

import company_search as cs
import fundamentals_view as fv
from test_fundamentals_view import bank_row, rows_for


def one(question):
    """The conditions of a question in short."""
    got = cs.asked(question)
    return got and [(c["figure"], c["side"], c["value"], c["typed"]) for c in got["conditions"]]


@pytest.mark.parametrize("question,wanted", [
    ("ROE above 20", [("roe", "above", 20.0, True)]), ("more than 20% roce", [("roce", "above", 20.0, True)]), ("companies with roce > 25 and pe under 30", [("roce", "above", 25.0, True), ("pe", "below", 30.0, True)]),
    ("low debt", [("debt_to_equity", "below", 0.5, False)]), ("debt to equity below 0.3", [("debt_to_equity", "below", 0.3, True)]), ("debt free companies", [("debt_to_equity", "below", 0.05, False)]), ("cheap stocks", [("pe", "below", 15.0, False)]),
    ("cheap with a P/E ratio below 10", [("pe", "below", 10.0, True)]), ("high profit growth", [("profit_growth", "above", 15.0, False)]), ("sales growth of more than 10", [("revenue_growth", "above", 10.0, True)]), ("high growth in sales", [("revenue_growth", "above", 15.0, False)]), ("dividend yield at least 3%", [("dividend_yield", "above", 3.0, True)]),
    ("ROE above 1,000", [("roe", "above", 1000.0, True)]), ("roe above 20.1234", [("roe", "above", 20.1234, True)]), ("roe above 123456789", None), ("profit growth exceeds -5%", [("profit_growth", "above", -5.0, True)]),
    ("debt to equity below 30%", [("debt_to_equity", "below", 0.3, True)]), ("ROE above 10 and ROE below 25", [("roe", "above", 10.0, True), ("roe", "below", 25.0, True)]), ("roe between 10 and 25%", [("roe", "above", 10.0, True), ("roe", "below", 25.0, True)]),
    ("P/E below 15 ROE above 20", [("roe", "above", 20.0, True), ("pe", "below", 15.0, True)]), ("debt free companies with debt below 0.01", [("debt_to_equity", "below", 0.01, True)]), ("roe above 10 and good roe", [("roe", "above", 10.0, True)]),
    ("tell me about growth", None), ("is it good?", None), ("what is roe", None), ("peace below 5", None)])
def test_what_a_question_asks_for(question, wanted):
    """A typed figure, the app's usual mark for a word like low, or nothing."""
    assert one(question) == wanted


@pytest.mark.parametrize("question,industry", [("IT companies", "Information Technology"), ("it companies with low debt", "Information Technology"), ("is it cheap", None), ("WHICH ARE GOOD, IS IT TRUE", None), ("pharma", "Healthcare"), ("banks", "Financial Services"), ("cement makers", "Construction Materials"), ("Construction Materials companies", "Construction Materials"), ("consumer services", "Consumer Services"), ("companies", None)])
def test_which_industry(question, industry):
    """By its usual names; the small word "it" is none. Every name is one of the stored list."""
    import nse_industry
    assert cs.industry_of(question) == industry and set(cs.INDUSTRIES) <= {m["industry"] for m in nse_industry.members().values()}


def test_a_long_text_takes_no_time():
    """The patterns end quickly on any text."""
    import time
    start = time.perf_counter()
    for text in ("roe " * 250, "above " * 160, "roe" + " " * 990 + "5", "9" * 1000, "low debt " * 110):
        cs.asked(text), cs.industry_of(text)
    assert time.perf_counter() - start < 2


def test_the_stored_filings_become_one_table(monkeypatch):
    """Makers by their group figures, one that filed only its own by those, a bank by its own table; without a price there is no P/E, and it counts as not known."""
    alone = [{**r, "basis": "standalone"} for r in rows_for("BBB")]
    monkeypatch.setattr(fv, "read_filings", lambda repo: [*rows_for("AAA"), *alone, bank_row("BANK", 2026)])
    monkeypatch.setattr(fv, "read_ex_dates", lambda repo: [])
    asked = []

    def prices(symbols):
        """One stock has a price."""
        asked.append(symbols)
        return {"AAA": 100.0}
    table = cs.load(None, dt.date(2026, 12, 28), prices)
    assert asked == [["AAA", "BANK", "BBB"]] and set(table.index) == {"AAA", "BBB", "BANK"} and list(table.columns) == list(cs.FIGURES) and not table.index.duplicated().any()
    assert table["roe"].notna().all() and pd.isna(table.loc["BANK", "debt_to_equity"]) and table["pe"].notna().tolist() == [s == "AAA" for s in table.index]
    names = {"AAA": {"name": "A", "industry": "Power"}, "BBB": {"name": "B", "industry": "Power"}, "BANK": {"name": "K", "industry": "Financial Services"}}
    found, pool, lacking = cs.search(table, names, [{"figure": "roe", "side": "above", "value": -1000.0, "typed": True}, {"figure": "debt_to_equity", "side": "above", "value": -1.0, "typed": True}], None)
    assert found["stock"].tolist() == ["AAA", "BBB"] and (pool, lacking) == (3, 1) and list(found.columns[:3]) == ["stock", "company", "industry"]
    exact = float(table.loc["AAA", "roe"])
    assert cs.search(table, names, [{"figure": "roe", "side": side, "value": exact, "typed": True} for side in cs.SIDES], "Power")[0]["stock"].tolist()[0] == "AAA"          # the mark itself counts, as the line says
    found, pool, lacking = cs.search(table, names, [{"figure": "pe", "side": "below", "value": 1e9, "typed": True}], "Power")
    assert found["stock"].tolist() == ["AAA"] and (pool, lacking) == (2, 1) and "industry" not in found.columns
    assert cs.beside(table, names, ["AAA", "BANK"])["figure"].tolist()[0] == "return on equity %"
    monkeypatch.setattr(fv, "read_filings", lambda repo: [])
    empty = cs.load(None, dt.date(2026, 12, 28), lambda s: {})
    assert len(cs.search(empty, names, [{"figure": "roe", "side": "above", "value": 1.0, "typed": True}], None)[0]) == 0
    swapped = {"AAA": {"name": "Zed", "industry": "Power"}, "BBB": {"name": "alpha", "industry": "Power"}}
    assert cs.search(table, swapped, [{"figure": "roe", "side": "above", "value": -1000.0, "typed": True}], "Power")[0]["stock"].tolist() == ["BBB", "AAA"]          # by the company's name
    assert cs.allowed({"figure": "debt_to_equity", "side": "below", "value": 0.3}, {30.0})["typed"] and not cs.allowed({"figure": "roe", "side": "above", "value": 0.3}, {30.0})["typed"]
    assert cs.load(None, dt.date(2026, 12, 28), lambda s: {}).empty
