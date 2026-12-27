"""Companies found by what they filed, asked for in words: "IT companies with ROE above 20 and low debt". Pure functions on the tables the page Companies shows.

A filter with the owner's own conditions, no score and no signal: the result is in the order of the alphabet, and every condition is written above it.
Failure model (written before the code):
- A word without a figure ("low debt") needs a mark: it is one of MARKS, and the card says that it is the app's usual mark.
- A company whose figure is not known is no company that fails: it is left out and counted.
- Banks and lenders have other statements: they are looked up in their own table, and a condition they have no figure for (debt, margins) leaves them out.
- A loss has no P/E: such a company never counts as cheap."""
from __future__ import annotations

import datetime as dt
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import pandas as pd

# figure: (its name on the page, the column of the bank table, the usual mark for "high", for "low", the ways people write it)
FIGURES: dict[str, tuple[str, str | None, float, float, str]] = {
    "roe": ("return on equity %", "return on equity %", 15.0, 8.0, r"roe|return on equity"), "roce": ("return on capital %", None, 15.0, 8.0, r"roce|return on capital(?: employed)?"),
    "net_margin": ("net margin %", None, 15.0, 5.0, r"net margins?|profit margins?|margins?"), "debt_to_equity": ("debt to equity", None, 2.0, 0.5, r"debts?(?: to equity| ratio)?|d/e|leverage|borrowings?"),
    "interest_coverage": ("profit against interest, times", None, 5.0, 1.5, r"interest cover(?:age)?"), "revenue_growth": ("sales growth %, last year", "income growth %", 15.0, 0.0, r"(?:sales|revenue|income) growth|growing sales|growth in sales"),
    "profit_growth": ("profit growth %, last year", "profit growth %", 15.0, 0.0, r"(?:profit|earnings) growth|growing profits?|(?<!sales )(?<!revenue )(?<!income )growth(?! in sales)"), "pe": ("P/E", "P/E", 40.0, 15.0, r"p/?e(?: ratio)?|price to earnings|valuations?"),
    "pb": ("P/B", "P/B", 5.0, 1.5, r"p/?b(?: ratio)?|price to book"), "dividend_yield": ("dividend yield %", None, 3.0, 1.0, r"dividend yields?|dividends?"), "cash_conversion_cfo_to_profit": ("cash behind the profit, times", None, 1.0, 0.5, r"cash (?:flow|behind|conversion)")}
SIDES = ("above", "below")
NO_DEBT = 0.05          # "debt free": a little is left for leases and the like
INDUSTRIES = {"Financial Services": r"banks?|banking|nbfcs?|lenders?|insurers?|insurance|financials?|finance", "Capital Goods": r"capital goods|engineering|defence|machinery", "Healthcare": r"healthcare|pharma\w*|hospitals?|drug\w*",
              "Automobile and Auto Components": r"autos?|automobiles?|cars?|auto components?", "Fast Moving Consumer Goods": r"fmcg|consumer goods|food", "Chemicals": r"chemicals?", "Information Technology": r"IT|it (?:companies|stocks|sector|firms)|software|tech\w*",
              "Consumer Services": r"consumer services|retail(?:ers)?|hotels?", "Metals & Mining": r"metals?|mining|steel", "Power": r"power|electricity|utilit\w+", "Oil Gas & Consumable Fuels": r"oil|gas|fuels?", "Consumer Durables": r"consumer durables|durables|jewell\w+",
              "Realty": r"realty|real estate|property", "Services": r"logistics|ports?|shipping", "Construction": r"construction|infra\w*", "Construction Materials": r"cement|construction materials", "Telecommunication": r"telecom\w*", "Textiles": r"textiles?",
              "Media Entertainment & Publication": r"media|entertainment"}
FIGURE = r"(-?\d{1,3}(?:,\d{2,3}){1,3}(?:\.\d{1,4})?|-?\d{1,7}(?:\.\d{1,4})?)(?![\d,.]*\d)( ?%| percent)?"          # a whole number or none: 1,000 is not 1
RATIOS = ("debt_to_equity", "cash_conversion_cfo_to_profit")          # stored as a share of one: "30%" means 0.3
ABOVE, BELOW = r"(?:above|over|more than|greater than|higher than|at least|minimum|min|>=?|exceed(?:s|ing)?)", r"(?:below|under|less than|lower than|at most|maximum|max|<=?|up to)"
HIGH, LOW = r"(?:high|higher|good|strong|great|best|solid|rising)", r"(?:low|lower|little|small|weak|poor|hardly any)"
PRICED = ("pe", "pb", "dividend_yield")          # these need a price
MOST = 60          # names shown


def _value(figure: str, number: str, percent: str | None) -> float:
    """The typed figure in the unit the figure is stored in."""
    value = float(number.replace(",", ""))
    return value / 100 if percent and figure in RATIOS else value


def _typed(text: str) -> tuple[list[tuple[str, str, float]], str]:
    """(every condition with a typed figure, the text without them). "ROE above 20" is read before "above 20 ROE", so that in "P/E below 15 ROE above 20" the 15 stays with the P/E."""
    found: list[tuple[str, str, float]] = []

    def take(pattern: str, read: Callable[[re.Match[str]], list[tuple[str, str, float]]]) -> None:
        """Keeps what a pattern finds and takes it out of the text."""
        nonlocal text
        for got in re.finditer(pattern, text):
            found.extend(read(got))
        text = re.sub(pattern, " ; ", text)
    joint = r"(?: (?:is|of|ratio|should be|must be))? ?"
    for figure, (*_, words) in FIGURES.items():
        take(rf"(?<!\w)(?:{words}){joint}(?:between|from) {FIGURE} (?:and|to) {FIGURE}", lambda m, f=figure: [(f, "above", _value(f, m[1], m[2] or m[4])), (f, "below", _value(f, m[3], m[4] or m[2]))])
        for side, sign in (("above", ABOVE), ("below", BELOW)):
            take(rf"(?<!\w)(?:{words}){joint}{sign} ?{FIGURE}(?: (?:and|but) (?={ABOVE}|{BELOW}))?", lambda m, f=figure, s=side: [(f, s, _value(f, m[1], m[2]))])
    for figure, (*_, words) in FIGURES.items():
        for side, sign in (("above", ABOVE), ("below", BELOW)):
            take(rf"{sign} ?{FIGURE}(?: of)? (?:{words})(?!\w)", lambda m, f=figure, s=side: [(f, s, _value(f, m[1], m[2]))])
    return found, text


def asked(question: str) -> dict[str, Any] | None:
    """{conditions: [{figure, side, value, typed: his own figure or the app's mark}], industry} that a question holds, or None without any condition."""
    text = " ".join(question.casefold().split())
    own, rest = _typed(text)
    found = [{"figure": f, "side": side, "value": value, "typed": True} for f, side, value in dict.fromkeys(own)]
    has = lambda figure: any(c["figure"] == figure for c in found)
    mark = lambda figure, side, value: found.append({"figure": figure, "side": side, "value": value, "typed": False})
    for figure, (_, _, high, low, words) in FIGURES.items():
        for side, sign, usual in (("above", HIGH, high), ("below", LOW, low)):
            if not has(figure) and (re.search(rf"(?<!\w){sign} (?:{words})(?!\w)", rest) or re.search(rf"(?<!\w)(?:{words}) (?:is )?{sign}(?!\w)", rest)):
                mark(figure, side, usual)
    if not has("debt_to_equity") and re.search(r"(?<!\w)(?:debt[ -]free|no debt|without debt|zero debt)(?!\w)", text):
        mark("debt_to_equity", "below", NO_DEBT)
    if not has("pe") and re.search(r"(?<!\w)(?:cheap|undervalued)(?!\w)", text):
        mark("pe", "below", FIGURES["pe"][3])
    return {"conditions": found, "industry": industry_of(question)} if found else None


def industry_of(question: str) -> str | None:
    """The one industry a question names. IT in capitals, or before "companies": the small word "it" is no industry."""
    text = question.casefold()
    question = text if question.upper() == question else question          # typed all in capitals: "IT" says nothing then
    if exact := [name for name in INDUSTRIES if name.casefold() in text]:
        return max(exact, key=len)          # "Construction Materials" is not "Construction", and "Consumer Services" not "Services"
    hits = [name for name, words in INDUSTRIES.items() if re.search(rf"(?<!\w)(?:{words})(?!\w)", question if name == "Information Technology" and not re.search(r"it (?:companies|stocks|sector|firms)|software|tech", text) else text)]
    return hits[0] if hits else None


def allowed(condition: Mapping[str, Any], typed: set[float]) -> dict[str, Any] | None:
    """A condition the AI made, kept only when it is one: a figure he typed, else the app's usual mark in place of whatever the AI thought of."""
    figure, side, value = condition.get("figure"), condition.get("side"), condition.get("value")
    if figure not in FIGURES or side not in SIDES:
        return None
    if isinstance(value, (int, float)) and figure in RATIOS and float(value) not in typed and round(float(value) * 100, 6) in typed:
        typed = typed | {float(value)}          # he typed 30%, the AI made 0.3 of it
    good = isinstance(value, (int, float)) and float(value) in typed
    return {"figure": figure, "side": side, "value": float(value) if good else FIGURES[figure][2 if side == "above" else 3], "typed": good}


def words(condition: Mapping[str, Any]) -> str:
    """One condition as a line."""
    return f"{FIGURES[condition['figure']][0]}: {condition['value']:g} or {'more' if condition['side'] == 'above' else 'less'}" + ("" if condition["typed"] else " (the app's usual mark: type your own figure to change it)")


def load(repo: Any, day: dt.date, prices: Callable[[Sequence[str]], Mapping[str, float]]) -> pd.DataFrame:
    """`everyone` from the stored yearly filings: group figures, else the company's own. `prices(symbols)` gives the last prices; a bonus or split since the filing is worked in."""
    import fundamentals_view as fv
    rows, ex_dates = fv.read_filings(repo), fv.read_ex_dates(repo)
    usable = prices(sorted({str(r["symbol"]) for r in rows}))
    makers, banks = [r for r in rows if r["statement"] != "bank"], [r for r in rows if r["statement"] == "bank"]
    group, _ = fv.ratio_table(makers, "consolidated", usable, ex_dates=ex_dates, until=day)
    alone, _ = fv.ratio_table([r for r in makers if r["symbol"] not in group.index], "standalone", usable, ex_dates=ex_dates, until=day)
    return everyone(pd.concat([t for t in (group, alone) if len(t)]) if len(group) or len(alone) else pd.DataFrame(), fv.bank_table(banks, usable, None, ex_dates, day))


def everyone(table: pd.DataFrame, finance: pd.DataFrame) -> pd.DataFrame:
    """All companies on file with FIGURES as columns; what a bank has no figure for is blank."""
    makers = table.reindex(columns=list(FIGURES))
    banks = pd.DataFrame({k: finance[bank] if bank in finance.columns else float("nan") for k, (_, bank, *_) in FIGURES.items()}, index=finance.index)
    both = pd.concat([makers, banks[~banks.index.isin(makers.index)]])
    return both.apply(pd.to_numeric, errors="coerce")


def search(companies: pd.DataFrame, names: Mapping[str, Mapping[str, str]], conditions: Sequence[Mapping[str, Any]], industry: str | None) -> tuple[pd.DataFrame, int, int]:
    """(those that meet every condition, by name; how many of the industry are on file; how many of them lack one of the figures)."""
    pool = companies.loc[[industry is None or names.get(s, {}).get("industry") == industry for s in companies.index]]
    used = list(dict.fromkeys(c["figure"] for c in conditions))
    known = pool[used].notna().all(axis=1)
    fits = known.copy()
    for c in conditions:
        fits &= pool[c["figure"]].ge(c["value"]) if c["side"] == "above" else pool[c["figure"]].le(c["value"])
    out = pool.loc[fits, used].rename(columns={k: v[0] for k, v in FIGURES.items()}).round(2)
    out.insert(0, "company", [names.get(s, {}).get("name", "") for s in out.index])
    if industry is None:
        out.insert(1, "industry", [names.get(s, {}).get("industry", "") for s in out.index])
    return out.sort_values("company", key=lambda c: c.astype(str).str.casefold(), kind="stable").rename_axis("stock").reset_index(), len(pool), int((~known).sum())


def beside(companies: pd.DataFrame, names: Mapping[str, Mapping[str, str]], stocks: Sequence[str]) -> pd.DataFrame:
    """The filed figures of a few companies next to each other, one column a company; rows nobody has are left out."""
    rows = companies.reindex(stocks).round(2).rename(columns={k: v[0] for k, v in FIGURES.items()}).T.dropna(how="all")
    return rows.rename_axis("figure").reset_index()
