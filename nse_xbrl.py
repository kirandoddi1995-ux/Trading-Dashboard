"""Turn one NSE annual-results XBRL file (in-bse-fin taxonomy, Ind-AS, non-bank) into canonical statement lines in INR crore.

Pure and stdlib only. Only facts of the whole entity count (contexts without a scenario/dimension, so segment and note breakdowns are ignored) and only the
filing's own fiscal period (the prior-year comparatives in the same file are ignored: each year is loaded from its own filing, which gives its own filing date).
A file that cannot be read, has an unknown rounding level, or whose balance sheet does not balance returns None: nothing partial is stored.
"""
from __future__ import annotations

import math
import xml.parsers.expat
from dataclasses import dataclass, field
from datetime import date
from typing import Any

# crore per one unit of the rounding level the filing declares (LevelOfRoundingUsedInFinancialStatements)
CRORE_PER_UNIT = {"crores": 1.0, "crore": 1.0, "lakhs": 0.01, "lakh": 0.01, "millions": 0.1, "million": 0.1, "thousands": 1e-4, "thousand": 1e-4, "actual": 1e-7, "units": 1e-7}
BALANCE_TOLERANCE = 0.01   # |assets - equity and liabilities| / assets

# statement -> line -> taxonomy element local name (first present wins)
DURATION = {
    "profit-loss": {"revenue": ("RevenueFromOperations",), "other_income": ("OtherIncome",), "interest_expense": ("FinanceCosts",),
                    "depreciation": ("DepreciationDepletionAndAmortisationExpense",), "pbt": ("ProfitBeforeTax",), "net_profit": ("ProfitOrLossAttributableToOwnersOfParent", "ProfitLossForPeriod")},
    "cash-flow": {"cfo": ("CashFlowsFromUsedInOperatingActivities",), "dividends_paid": ("DividendsPaidClassifiedAsFinancingActivities",)},
}
INSTANT = {"balance-sheet": {"total_assets": ("Assets",), "current_assets": ("CurrentAssets",), "current_liabilities": ("CurrentLiabilities",), "inventory": ("Inventories",),
                             "receivables": ("TradeReceivablesCurrent",), "payables": ("TradePayablesCurrent",), "cash": ("CashAndCashEquivalents",),
                             "equity": ("EquityAttributableToOwnersOfParent", "Equity"), "retained_earnings": ("OtherEquity",), "long_term_debt": ("BorrowingsNoncurrent",),
                             "total_liabilities": ("Liabilities",)}}
EPS_PREFIX = "BasicEarningsLossPerShare"   # the taxonomy spells EPS elements BasicEarningsLossPerShare<...>Operations
CHECK_ELEMENTS = ("Assets", "EquityAndLiabilities")


@dataclass
class Instance:
    """What the XBRL file holds: contexts {id: (start, end, instant, dimensional)}, finite numeric facts [(element, context id, value)], the rounding facts and the fiscal year end text."""
    contexts: dict[str, tuple[date | None, date | None, date | None, bool]] = field(default_factory=dict)
    facts: list[tuple[str, str, float]] = field(default_factory=list)
    roundings: list[tuple[str, str]] = field(default_factory=list)   # (context id or "", text) of every LevelOfRoundingUsedInFinancialStatements fact
    year_end: date | None = None


def _date(text: str) -> date | None:
    """ISO date from text, None when it is not one."""
    try:
        return date.fromisoformat(text.strip()[:10])
    except ValueError:
        return None


def parse_instance(body: bytes) -> Instance | None:
    """Read contexts, numeric facts and header texts with expat; a DOCTYPE is refused (no entity tricks); None when the body is not XML, has no facts, or holds a non-finite number."""
    inst = Instance()
    stack: list[str] = []
    text: list[str] = []
    state: dict[str, Any] = {"ctx": None, "fact": None, "bad": False}

    def refuse(*_a):
        """A DOCTYPE has no place in an XBRL instance."""
        raise xml.parsers.expat.ExpatError("doctype refused")

    def start(name: str, attrs: dict[str, str]) -> None:
        """Track the open element; a context opens a record, a fact with a contextRef is remembered for its text."""
        local = name.split(":")[-1]
        stack.append(local)
        text.clear()
        if local == "context":
            state["ctx"] = [attrs.get("id", ""), None, None, None, False]
        elif state["ctx"] is not None and local in ("scenario", "explicitMember", "typedMember"):
            state["ctx"][4] = True
        elif "contextRef" in attrs and state["ctx"] is None:
            state["fact"] = (local, attrs["contextRef"])   # the rounding header carries one too, so its scale can be tied to the right period
        else:
            state["fact"] = (local, "") if local in ("LevelOfRoundingUsedInFinancialStatements", "DateOfEndOfFinancialYear") else None

    def end(name: str) -> None:
        """Close the element: store a context's dates, a numeric fact, or a header text."""
        local = stack.pop() if stack else name
        value = "".join(text).strip()
        ctx = state["ctx"]
        if ctx is not None:
            if local == "startDate":
                ctx[1] = _date(value)
            elif local == "endDate":
                ctx[2] = _date(value)
            elif local == "instant":
                ctx[3] = _date(value)
            elif local == "context":
                inst.contexts[ctx[0]] = (ctx[1], ctx[2], ctx[3], ctx[4])
                state["ctx"] = None
        elif state["fact"] and state["fact"][0] == local:
            if local == "LevelOfRoundingUsedInFinancialStatements":
                inst.roundings.append((state["fact"][1], value.lower()))
            elif local == "DateOfEndOfFinancialYear":
                inst.year_end = _date(value)
            elif state["fact"][1]:
                try:
                    number = float(value.replace(",", ""))
                except ValueError:
                    number = None   # a text fact or an empty one
                if number is not None and not math.isfinite(number):
                    state["bad"] = True   # NaN or INF: the whole filing is refused
                elif number is not None:
                    inst.facts.append((local, state["fact"][1], number))
            state["fact"] = None
        text.clear()

    parser = xml.parsers.expat.ParserCreate()
    parser.StartElementHandler, parser.EndElementHandler = start, end
    parser.CharacterDataHandler = text.append
    parser.StartDoctypeDeclHandler = refuse
    try:
        parser.Parse(body, True)
    except xml.parsers.expat.ExpatError:
        return None
    return inst if inst.facts and not state["bad"] else None


def _pick(inst: Instance, element: str, want: Any) -> float | None:
    """The value of `element` in the first whole-entity context for which `want(start, end, instant)` holds."""
    for name, ctx, value in inst.facts:
        if name == element:
            start, end, instant, dimensional = inst.contexts.get(ctx, (None, None, None, True))
            if not dimensional and want(start, end, instant):
                return value
    return None


def _rounding(inst: Instance, want: Any) -> str | None:
    """The rounding text declared for the filing's own period: the first whole-entity context matching `want`, or a context-less header. None when no declaration is tied to the filing's own period."""
    for ctx, text in inst.roundings:
        start, end, instant, dimensional = inst.contexts.get(ctx, (None, None, None, ctx != ""))
        if (ctx == "" or not dimensional) and (ctx == "" or want(start, end, instant)):
            return text
    return None   # no declaration tied to this period: the unit is unknown, so nothing is trusted (a wrong scale would still balance)


def _first(inst: Instance, elements: tuple[str, ...], want: Any) -> float | None:
    """The value of the first of `elements` that the file holds for the period."""
    return next((v for v in (_pick(inst, e, want) for e in elements) if v is not None), None)


def _eps(inst: Instance, want: Any) -> float | None:
    """Basic EPS for the year: the continuing-and-discontinued figure when the file has one, else the first other basic-EPS element. One of discontinued operations alone is never used."""
    names = sorted({n for n, _, _ in inst.facts if n.startswith(EPS_PREFIX) and ("Discontinued" not in n or "ContinuingAndDiscontinued" in n)}, key=lambda n: ("ContinuingAndDiscontinued" not in n, n))
    return next((v for v in (_pick(inst, n, want) for n in names) if v is not None), None)


def _derive(inst: Instance, out: dict[str, dict[str, float]], scale: float, at: Any, year: Any) -> None:
    """Add the derived lines in place (see `statements`)."""
    pl, bs = out["profit-loss"], out["balance-sheet"]
    eps = _eps(inst, year)
    if eps is not None:
        pl["eps"] = eps   # per share: never scaled
    if "pbt" in pl and "interest_expense" in pl:
        pl["ebit"] = pl["pbt"] + pl["interest_expense"] - pl.get("other_income", 0.0)
        if "depreciation" in pl:
            pl["ebitda"] = pl["ebit"] + pl["depreciation"]
    borrowing = [b for b in (_pick(inst, e, at) for e in ("BorrowingsNoncurrent", "BorrowingsCurrent")) if b is not None]
    if borrowing:
        bs["total_debt"] = sum(borrowing) * scale
    if "total_assets" in bs and "equity" in bs:          # also over a reported total, which leaves out minority interest: one meaning for every source
        bs["total_liabilities"] = bs["total_assets"] - bs["equity"]
    if "dividends_paid" in out["cash-flow"]:
        out["cash-flow"]["dividends_paid"] = -abs(out["cash-flow"]["dividends_paid"])   # stored negative, as the Moneycontrol rows do; filers differ in the sign they report


def statements(body: bytes, period_end: date, unit: float | None = None) -> dict[str, dict[str, float]] | None:
    """{statement: {line: INR crore}} for the fiscal year ending `period_end`, or None when the file is unreadable, its rounding level unknown, nothing maps, or the balance sheet does not balance.

    Derived lines: ebit = pbt + finance costs - other income (operating, so other income never lifts EBITDA); ebitda = ebit + depreciation; total_debt = non-current + current borrowings;
    total_liabilities = assets - equity of the parent's owners, as in the other loaders (minority interest counts as a liability); the reported total only when one of the two is missing. eps is the basic EPS of continuing and discontinued operations, else of continuing operations."""
    inst = parse_instance(body)
    if inst is None:
        return None
    year = lambda start, end, instant: end == period_end and start is not None and 350 <= (end - start).days <= 380   # noqa: E731
    at = lambda start, end, instant: instant == period_end   # noqa: E731
    level = _rounding(inst, lambda *c: year(*c) or at(*c))
    if unit is None and level not in CRORE_PER_UNIT:
        return None
    scale = CRORE_PER_UNIT[level] if unit is None else unit          # `unit`: crore per unit when the caller knows it better than the file's header
    out: dict[str, dict[str, float]] = {}
    for table, want in ((DURATION, year), (INSTANT, at)):
        for statement, lines in table.items():
            found = {line: _first(inst, elements, want) for line, elements in lines.items()}
            out[statement] = {line: value * scale for line, value in found.items() if value is not None}
    assets, claims = (_pick(inst, e, at) for e in CHECK_ELEMENTS)
    if not assets or claims is None or abs(assets - claims) / abs(assets) > BALANCE_TOLERANCE:
        return None
    _derive(inst, out, scale, at, year)
    result = {s: {k: round(v, 4) for k, v in lines.items()} for s, lines in out.items() if lines}   # crore to 4 places: no binary float noise in stored rows
    return result if "profit-loss" in result and "balance-sheet" in result else None


DIAGNOSE_ELEMENTS = ("Assets", "EquityAndLiabilities", "RevenueFromOperations", "ProfitBeforeTax")


def _pl_spans(inst: Instance) -> list[int]:
    """Distinct inclusive day-spans of the dated whole-entity contexts holding revenue or PBT, from every fact (not a sample)."""
    out: set[int] = set()
    for name, ctx, _ in inst.facts:
        start, end, _instant, dimensional = inst.contexts.get(ctx, (None, None, None, True))
        if name in DIAGNOSE_ELEMENTS[2:] and not dimensional and start and end:
            out.add((end - start).days + 1)
    return sorted(out)


def diagnose(body: bytes, period_end: date) -> dict[str, Any]:
    """Why `statements` refused a file, without any financial value: whether the file holds a 12-month profit-and-loss context (`annual_pl`), the day-spans of its whole-entity revenue/PBT contexts (`pl_day_spans`), counts, the rounding texts with their contexts, and for the key elements every context they sit in (id, dates, dimensional flag), plus the first contexts of the file and the balance ratio over whichever contexts hold the balance elements."""
    inst = parse_instance(body)
    if inst is None:
        return {"parsed": False, "bytes": len(body)}
    show = lambda ctx: [ctx, *(str(d) if d else None for d in inst.contexts.get(ctx, (None, None, None, None))[:3]), inst.contexts.get(ctx, (0, 0, 0, None))[3]]   # noqa: E731
    where = {e: [show(c) for n, c, _ in inst.facts if n == e][:6] for e in DIAGNOSE_ELEMENTS}
    at = lambda start, end, instant: instant == period_end   # noqa: E731
    year = lambda start, end, instant: end == period_end and start is not None and 350 <= (end - start).days <= 380   # noqa: E731
    spans = _pl_spans(inst)
    annual_pl = _eps(inst, year) is not None or any(_first(inst, els, year) is not None for els in DURATION["profit-loss"].values())   # every P&L source `statements` accepts; False for a quarter-format file filed under "Annual"
    assets, claims = (_pick(inst, e, at) for e in CHECK_ELEMENTS)
    return {"parsed": True, "annual_pl": annual_pl, "pl_day_spans": spans, "period_end": str(period_end), "facts": len(inst.facts), "contexts": len(inst.contexts),
            "dimensional": sum(1 for c in inst.contexts.values() if c[3]), "roundings": [[c, t, show(c)] for c, t in inst.roundings[:4]],
            "where": where, "first_contexts": [show(c) for c in list(inst.contexts)[:8]],
            "assets_found": assets is not None, "claims_found": claims is not None, "ratio": round(claims / assets, 4) if assets and claims is not None else None}
