"""Quarterly results, quarterly ownership and the yearly statements of the NIFTY 500 from NSE's own filings (list API + XBRL files) into `quant_app.fundamental_filings` and `quant_app.shareholding_snapshots`. Free: no key, no credits.

Results: NSE's integrated filings, which begin with the quarter ended March 2025. Every kind of company is read (banks, lenders and insurers too): `revenue` is revenue from operations, for a bank its total income, for an insurer its net premium.
Yearly statements: the March filings hold the whole year with its balance sheet and cash flow. Companies get the lines of the other annual sources plus `net_profit_checked` where the EPS confirms the profit; banks and lenders get one row of their own
(`statement` 'bank'), which the ratios of ordinary companies never read. Insurers and years that do not end in March are left out.
Ownership: promoters, foreign institutions, domestic institutions (mutual funds also on their own) and small shareholders, in % of all shares.
Insert-only and resumable: only a filing newer than the stored one of its quarter is downloaded, so a weekly run costs one list per company plus the new files. No orders, no app change.
Failure model (written before the code):
- A filing that is unreadable, lacks its own quarter or whose shares do not add up is skipped and logged, never guessed; a download that may succeed later fails the company, which is tried again next run.
- The files state money in rupees. A filer who sent crores or lakhs as rupees would be wrong by 100,000 times or more: a quarter whose revenue is over 50 times away from the company's other quarters is refused, and so is one whose profit and EPS
  give an impossible number of shares (EPS is never in crores: that catches a company that is wrong in every quarter).
- Many groups fill in the owners' share of the profit wrongly (0, or another line's figure; seen 23 Dec 2026 in 20 of 99 files). EPS times the number of shares says what it must be: of the figures the file offers the nearest is
  taken, and when none is within 15% of it the profit is left blank. An owners' share that adds up with the minority's to the whole profit is
  kept when it is within 40%: the share count is the year-end's, and an issue of shares in the year moves it (8 of 334 yearly files, 24 Dec 2026). Without EPS or a believable share count the figures are taken in the order of LINES, a 0 beside a real EPS excepted.
- A bank's consolidated file often holds 0 for bad loans and capital ratios: not filled in, so left out, never shown as zero, and the bank's own file of that year is read beside it as a standalone row. A balance sheet that does not balance, or a profit that contradicts the EPS, is not stored.
- A company that reports consolidated figures now is read consolidated, else standalone: the two are never mixed in one row.
- Two filings for one quarter: the newest speaks, even when it restores the figures of the first. A stopped run keeps what it stored.
- NSE changes the form of its files: every file would be skipped one by one and nothing said. A run in which over half of the recent files are unusable ends red.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import statistics
import sys
import time
import urllib.parse
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any

import exchange_probe as ep
import fundamental_ingest as fi
import fundamental_load as fl
import nse_fundamental_load as nfl
import nse_industry
import nse_xbrl as nx

log = logging.getLogger("nse_quarterly_load")
API = "https://www.nseindia.in/api/"
SOURCE = "nse-xbrl/integrated-filing-v3"          # v3: the owners' profit stands when the file adds up, see `_profit`; a new number makes every filing be read again, and the row observed last speaks
QUARTERS = 9                             # a year of year-on-year changes and one more quarter
RESULTS_SINCE, OWNERS_SINCE = date(2025, 3, 31), date(2025, 6, 30)          # the first quarters filed in the forms read here; older ownership files name their tables differently
CRORE = 1e-7                             # the files are in rupees
OUTLIER = 50.0
RECENT = timedelta(days=30)              # an old unusable file is read again every run and says nothing about today's form
MIN_JUDGED = 5
PROFIT_FIT = 0.15                        # share issues, treasury shares and payments on perpetual bonds move profit / EPS by up to about an eighth
SUMS_FIT, SUMS_ERROR = 0.4, 0.01         # an owners' profit that adds up with the minority's to the whole may be this far from EPS x year-end shares: a big share issue in the year does that
SHARES = (2e6, 1e12)                     # profit / EPS must give a number of shares a listed company can have: the smallest count in the NIFTY 500 is about 4 million
QUARTER_DAYS = (80, 100)
# line -> elements, the first one present wins; the names differ between companies, banks, life and general insurers
LINES = {"revenue": ("RevenueFromOperations", "NetPremiumIncome", "PremiumEarned", "Income"), "other_income": ("OtherIncome",), "interest_expense": ("FinanceCosts", "InterestExpended"),
         "depreciation": ("DepreciationDepletionAndAmortisationExpense",), "pbt": ("ProfitBeforeTax", "ProfitLossFromOrdinaryActivitiesBeforeTax", "ProfitLossBeforeTax"),
         "net_profit": ("ProfitOrLossAttributableToOwnersOfParent", "ProfitLossAfterTaxesMinorityInterestAndShareOfProfitLossOfAssociates", "ProfitLossForPeriod", "ProfitLossForThePeriod",
                        "ProfitLossAfterTaxAndExtraordinaryItems", "ProfitLossAfterTax")}
EPS = ("BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations", "BasicEarningsLossPerShareFromContinuingOperations", "BasicEarningsPerShareAfterExtraordinaryItems")
SHARE = "ShareholdingAsAPercentageOfTotalNumberOfShares"
OWNERS = {"promoter": "ShareholdingOfPromoterAndPromoterGroup", "public": "PublicShareholding", "fii": "InstitutionsForeign", "dii": "InstitutionsDomestic", "mutual_funds": "MutualFundsOrUTI",
          "retail": "ResidentIndividualShareholdersHoldingNominalShareCapitalUpToRsTwoLakh"}
WHOLE = "ShareholdingPattern"

RESULTS_STATE = f"SELECT symbol, period_end, basis, max(available_at), (array_agg((lines->>'revenue')::float8 ORDER BY available_at DESC))[1] FROM quant_app.fundamental_filings WHERE period_type = 'quarterly' AND source LIKE '{SOURCE}#%' GROUP BY 1, 2, 3"
ANNUAL = "nse-xbrl/integrated-annual-v2"          # v2: see `_profit`; the readers leave v1 out
NEVER = datetime(2000, 1, 1, tzinfo=timezone.utc)          # when this source has no filing of that year yet
# one row a year: when NSE's filing was seen, the revenue any source states (the scale check), and 1 for a bank whose group year leaves figures out
ANNUAL_STATE = (f"SELECT symbol, period_end, basis, max(available_at) FILTER (WHERE source LIKE '{ANNUAL}#%'), (array_agg(coalesce((lines->>'revenue')::float8, (lines->>'interest_earned')::float8 + (lines->>'other_income')::float8) ORDER BY available_at DESC) FILTER (WHERE lines ? 'revenue' OR statement = 'bank'))[1], "
                f"max(CASE WHEN source LIKE '{ANNUAL}#%' AND statement = 'bank' AND (lines->>'kind')::float8 = 0 AND NOT lines ?& ARRAY['gnpa', 'cet1'] THEN 1 END) "
                "FROM quant_app.fundamental_filings WHERE period_type = 'annual' AND source NOT LIKE 'nse-xbrl/integrated-annual-v1#%' GROUP BY 1, 2, 3")
YEAR_DAYS = (350, 380)
LENDER_LOANS = 0.4                       # a finance company with at least this share of its assets lent out is a lender; the others are brokers, fund houses, exchanges
BANK, LENDER, OTHER = 0.0, 1.0, 2.0      # `kind` in a 'bank' row
OWNERS_STATE = "SELECT symbol, quarter_end, '', max(available_at), NULL FROM quant_app.shareholding_snapshots WHERE holding_pct ? 'promoter' GROUP BY 1, 2"


@dataclass(frozen=True)
class Filing:
    """One filing NSE lists: the quarter's last day, its basis ('' for ownership), the file and when it became public."""
    end: date
    basis: str
    url: str
    seen: datetime


State = Mapping[tuple[str, date, str], tuple[Any, ...]]          # (symbol, end, basis): when the stored filing was seen, its revenue, and what the kind adds


def _day(text: Any) -> date | None:
    """30-SEP-2026 as a date when it is a quarter's last day, else None."""
    try:
        day = datetime.strptime(str(text), "%d-%b-%Y").date()
    except ValueError:
        return None
    return day if (day.month, day.day) in ((3, 31), (6, 30), (9, 30), (12, 31)) else None


def _impossible(profit: float, eps: float | None) -> bool:
    """Whether profit (crore) over EPS gives a number of shares no listed company has: a wrong unit. A tiny EPS is too coarsely rounded to judge by."""
    return bool(eps and abs(eps) >= 0.1 and profit and not SHARES[0] <= abs(profit / CRORE / eps) <= SHARES[1])


def _seen(text: Any) -> datetime | None:
    """NSE's IST broadcast time as UTC."""
    try:
        return datetime.strptime(str(text), "%d-%b-%Y %H:%M:%S").replace(tzinfo=nfl.IST).astimezone(timezone.utc)
    except ValueError:
        return None


def _newest(found: Sequence[Filing], since: date) -> list[Filing]:
    """The newest filing of each quarter from `since` on, newest quarter first, QUARTERS quarters at most."""
    best: dict[tuple[date, str], Filing] = {}
    for f in sorted((f for f in found if f.end >= since), key=lambda f: f.seen):
        best[(f.end, f.basis)] = f
    return sorted(best.values(), key=lambda f: f.end, reverse=True)[:QUARTERS]


def _listed(body: bytes) -> list[Filing]:
    """Every financial filing of the answer, both bases."""
    records = json.loads(body).get("data") or []
    return [Filing(end, basis, r["xbrl"], seen) for r in records if "Financials" in str(r.get("type")) and (end := _day(r.get("qe_Date"))) and (seen := _seen(r.get("broadcast_Date")))
             and (basis := str(r.get("consolidated")).lower()) in ("consolidated", "standalone") and ep.nse_url(r.get("xbrl"))]


def listed_results(body: bytes) -> list[Filing]:
    """The financial filings to read, on one basis: consolidated when the newest quarter has it, else standalone."""
    found = _listed(body)
    if not found:
        return []
    newest = max(f.end for f in found)
    basis = "consolidated" if any(f.end == newest and f.basis == "consolidated" for f in found) else "standalone"
    return _newest([f for f in found if f.basis == basis], RESULTS_SINCE)


def listed_owners(body: bytes) -> list[Filing]:
    """The shareholding patterns to read."""
    return _newest([Filing(end, "", r["xbrl"], seen) for r in json.loads(body) if (end := _day(r.get("date"))) and (seen := _seen(r.get("broadcastDate"))) and ep.nse_url(r.get("xbrl"))], OWNERS_SINCE)


def _profit(inst: nx.Instance, first: float, eps: float | None, quarter: Callable[..., bool]) -> tuple[float, bool | None]:
    """The owners' profit in crore and whether the file's own EPS and share count confirm it. They confirm the owners' figure when it and the minority's add up to the whole and the EPS is roughly right for it, else the nearest figure offered (True), or none (False, with that figure); None: they cannot say, `first` (in the order of LINES) stands."""
    paid, face, minority = (nx._pick(inst, name, quarter) for name in ("PaidUpValueOfEquityShareCapital", "FaceValueOfEquityShareCapital", "ProfitOrLossAttributableToNonControllingInterests"))
    whole, shares = nx._first(inst, LINES["net_profit"][2:], quarter), paid / face if paid and face else 0.0
    if not (eps and abs(eps) >= 0.1 and SHARES[0] <= shares <= SHARES[1]):
        return (whole * CRORE if first == 0 and eps and whole is not None else first), None          # an owners' share left at 0 beside a real EPS
    offered = [v for name in LINES["net_profit"] if (v := nx._pick(inst, name, quarter)) is not None]
    if whole is not None and minority is not None:
        offered.append(whole - minority)
    wanted = eps * shares
    owners = nx._pick(inst, LINES["net_profit"][0], quarter)
    if owners and whole is not None and minority is not None and abs(owners + minority - whole) <= SUMS_ERROR * abs(whole) and abs(owners / wanted - 1.0) <= SUMS_FIT:
        return owners * CRORE, True
    best = min(offered, key=lambda v: abs(v - wanted))
    return best * CRORE, abs(best / wanted - 1.0) <= PROFIT_FIT


def quarter_lines(xml: bytes, end: date) -> dict[str, float] | None:
    """The quarter's own lines in INR crore (EPS in rupees), None without revenue and any profit figure; the profit alone is left out when it contradicts the EPS (see `_profit`). `ebitda` = profit before tax + finance costs - other income + depreciation, only where revenue comes from operations."""
    inst = nx.parse_instance(xml)
    if inst is None:
        return None

    def quarter(start: date | None, stop: date | None, _instant: date | None) -> bool:
        """The three months ending on `end`."""
        return stop == end and start is not None and QUARTER_DAYS[0] <= (stop - start).days <= QUARTER_DAYS[1]
    out = {line: value * CRORE for line, elements in LINES.items() if (value := nx._first(inst, elements, quarter)) is not None}
    eps = nx._first(inst, EPS, quarter)
    if "revenue" not in out or "net_profit" not in out:
        return None
    out["net_profit"], fits = _profit(inst, out["net_profit"], eps, quarter)
    if nx._pick(inst, "RevenueFromOperations", quarter) is not None and {"pbt", "interest_expense", "depreciation"} <= out.keys():
        out["ebitda"] = out["pbt"] + out["interest_expense"] - out.get("other_income", 0.0) + out["depreciation"]
    if not fits and _impossible(out["net_profit"], eps):          # so every line is wrong
        return None
    if fits is False:
        del out["net_profit"]
    return {k: round(v, 4) for k, v in (out | ({} if eps is None else {"eps": eps})).items()}


def financial_lines(inst: nx.Instance, year: Callable[..., bool], at: Callable[..., bool]) -> dict[str, float] | None:
    """One year of a bank or finance company in INR crore, in the names `fundamental_ratios.bank_ratios` reads; None when the balance sheet does not balance or interest, equity or assets are missing.
    A bank files net advances: gross = net + provisions held, provisions held = gross less net bad loans."""
    def flow(name: str) -> float:
        """A figure of the year, 0 when absent."""
        return nx._pick(inst, name, year) or 0.0

    def stock(name: str) -> float:
        """A figure of the last day, 0 when absent."""
        return nx._pick(inst, name, at) or 0.0
    bank = nx._pick(inst, "CapitalAndLiabilities", at) is not None
    assets, claims = stock("Assets"), stock("CapitalAndLiabilities" if bank else "EquityAndLiabilities")
    equity = stock("Capital") + stock("ReservesAndSurplus") if bank else stock("EquityAttributableToOwnersOfParent") or stock("Equity")
    if assets <= 0 or equity == 0 or abs(assets - claims) > nx.BALANCE_TOLERANCE * assets or flow("Income") <= 0:
        return None
    paid = flow("InterestExpended") if bank else flow("FinanceCosts")
    out = {"interest_earned": flow("InterestEarned"), "interest_expended": paid, "other_income": flow("Income") - flow("InterestEarned"), "total_assets": assets, "equity": equity, "deposits": stock("Deposits"),
           "opex": flow("OperatingExpenses") if bank else flow("Expenses") - paid - flow("ImpairmentOnFinancialInstruments"), "provisions": flow("ProvisionsOtherThanTaxAndContingencies" if bank else "ImpairmentOnFinancialInstruments"),
           "net_advances": stock("Advances" if bank else "Loans"), "borrowings": stock("Borrowings") + stock("DebtSecurities") + stock("SubordinatedLiabilities")}
    bad, bad_net = flow("GrossNonPerformingAssets"), flow("NonPerformingAssets")
    if bank and bad > 0 and 0 < bad_net <= bad:
        out |= {"gnpa": bad, "nnpa": bad_net, "provisions_held_npa": bad - bad_net, "gross_advances": out["net_advances"] + bad - bad_net}
    out = {k: v * CRORE for k, v in out.items()}
    if (core := flow("CET1Ratio")) > 0:
        out["cet1"] = core * 100.0 if core <= 1.0 else core          # filed as 0.1686 or as 16.86
    return out | {"kind": BANK if bank else LENDER if stock("Loans") >= LENDER_LOANS * assets else OTHER}


def year_statements(xml: bytes, end: date) -> dict[str, dict[str, float]] | None:
    """{statement: lines in INR crore} of the fiscal year ending `end`; None when it cannot be used, {} for an insurer."""
    inst = nx.parse_instance(xml)
    if inst is None:
        return None

    def year(start: date | None, stop: date | None, _instant: date | None) -> bool:
        """The twelve months ending on `end`."""
        return stop == end and start is not None and YEAR_DAYS[0] <= (stop - start).days <= YEAR_DAYS[1]

    def at(_start: date | None, _stop: date | None, instant: date | None) -> bool:
        """The last day itself."""
        return instant == end
    if nx._pick(inst, "SourcesOfFunds", at) is not None:
        return {}
    if nx._pick(inst, "InterestEarned", year) is not None:
        lines = financial_lines(inst, year, at)
        out = {"bank": lines} if lines else None
    else:
        out = nx.statements(xml, end, CRORE)
        if out and "revenue" not in out["profit-loss"]:
            out = None
    if out is None:
        return None
    main = out.get("bank") or out["profit-loss"]
    eps = nx._first(inst, EPS, year)
    if eps is not None:
        main["eps"] = eps
    first = nx._first(inst, LINES["net_profit"], year)
    main.pop("net_profit", None)
    if first is not None:
        profit, fits = _profit(inst, first * CRORE, eps, year)
        if not fits and _impossible(profit, eps):
            return None
        if fits is not False:
            main["net_profit"] = profit
        if fits:
            main["net_profit_checked"] = profit
    return {s: {k: round(v, 4) for k, v in lines.items()} for s, lines in out.items()}


def owners(xml: bytes) -> dict[str, float] | None:
    """Each group's % of all shares, None when the file is unreadable or promoters and public exceed the whole. A group the file does not name holds nothing that was reported: it is left out, not zero, except promoters."""
    inst = nx.parse_instance(xml)
    if inst is None:
        return None
    held = {ctx.rsplit("_ContextI", 1)[0]: value for name, ctx, value in inst.facts if name == SHARE}          # single holders sit in ..._Context15 and the like
    whole = held.get(WHOLE)
    if not whole or "PublicShareholding" not in held:
        return None
    out = {group: round(held[name] / whole * 100.0, 4) for group, name in OWNERS.items() if name in held}
    out.setdefault("promoter", 0.0)          # a company without a promoter files no promoter table
    parts = out["promoter"] + out["public"]
    return out if all(0.0 <= v <= 100.0 for v in out.values()) and 85.0 <= parts <= 100.5 and out.get("fii", 0.0) + out.get("dii", 0.0) <= out["public"] + 0.5 else None          # the rest: shares under depositary receipts and employee trusts


def odd(revenue: float, others: Sequence[float]) -> bool:
    """Whether a quarter's revenue is OUTLIER times away from the middle of the company's other quarters."""
    usual = statistics.median(others) if others else 0.0
    return usual > 0 and not usual / OUTLIER <= revenue <= usual * OUTLIER


def result_rows(symbol: str, read: Sequence[tuple[Filing, bytes]], stored: Mapping[date, float], now: datetime) -> list[dict[str, Any]]:
    """The rows of one company's newly read results; `stored` = revenue of its quarters already on file, on the same basis."""
    found = {f: lines for f, xml in read if (lines := quarter_lines(xml, f.end))}
    for f, _ in read:
        if f not in found:
            log.warning("%s %s %s: no usable quarter in the file, skipped", symbol, f.end, f.basis)
    revenue = {**stored, **{f.end: lines["revenue"] for f, lines in found.items()}}
    rows = []
    for f, lines in found.items():
        if odd(lines["revenue"], [v for end, v in revenue.items() if end != f.end]):
            log.warning("%s %s %s: revenue is out of line with its other quarters (wrong unit?), skipped", symbol, f.end, f.basis)
            continue
        rows.append(fi.filing_row(symbol, f.end, f.basis, "profit-loss", lines, observed_at=now, available_at=f.seen, period_type="quarterly", source=f"{SOURCE}#{f.seen:%Y%m%dT%H%M%S}"))
    return rows


def listed_years(body: bytes) -> list[Filing]:
    """The results filings of March quarters: they hold the whole year."""
    return [f for f in listed_results(body) if f.end.month == 3]


def listed_own_years(body: bytes) -> list[Filing]:
    """The March filings of the company alone, without its subsidiaries."""
    return [f for f in _newest([f for f in _listed(body) if f.basis == "standalone"], RESULTS_SINCE) if f.end.month == 3]


def _silent(row: Mapping[str, Any]) -> bool:
    """A bank's group year that leaves out its bad loans or its core capital: the bank's own file states them."""
    return row["basis"] == "consolidated" and row["statement"] == "bank" and (lines := json.loads(row["lines"]))["kind"] == BANK and not {"gnpa", "cet1"} <= set(lines)


def _sales(found: Mapping[str, Mapping[str, float]] | None) -> float | None:
    """The year's revenue, for a bank or lender its income: what the scale of a file is judged by."""
    bank = (found or {}).get("bank")
    return bank["interest_earned"] + bank["other_income"] if bank else (found or {}).get("profit-loss", {}).get("revenue")


def year_rows(symbol: str, read: Sequence[tuple[Filing, bytes]], stored: Mapping[date, float], now: datetime) -> list[dict[str, Any]]:
    """The rows of one company's newly read years, one a statement; `stored` = revenue of its years on file, from any source, on the same basis."""
    years = {f: year_statements(xml, f.end) for f, xml in read}
    revenue = {**{f.end: sales for f, found in years.items() if (sales := _sales(found))}, **stored}          # a figure on file is the measure, not one of these files
    rows = []
    for f, found in years.items():
        if found is None:
            log.warning("%s %s %s: no usable year in the file, skipped", symbol, f.end, f.basis)
        elif (sales := _sales(found)) is not None and odd(sales, [v for end, v in revenue.items() if end != f.end]):
            log.warning("%s %s %s: revenue is out of line with its other years (wrong unit?), skipped", symbol, f.end, f.basis)
            continue
        rows += [fi.filing_row(symbol, f.end, f.basis, statement, lines, observed_at=now, available_at=f.seen, source=f"{ANNUAL}#{f.seen:%Y%m%dT%H%M%S}") for statement, lines in (found or {}).items() if lines]
    return rows


def owner_rows(symbol: str, read: Sequence[tuple[Filing, bytes]], _stored: Mapping[date, float], now: datetime) -> list[dict[str, Any]]:
    """The rows of one company's newly read shareholding patterns."""
    rows = []
    for f, xml in read:
        held = owners(xml)
        if held is None:
            log.warning("%s %s: the shareholding pattern is unreadable or does not add up, skipped", symbol, f.end)
            continue
        rows.append(fi.shareholding_row(symbol, f.end, held, observed_at=now, available_at=f.seen, origin=f"{f.seen:%Y%m%dT%H%M%S}|"))
    return rows


@dataclass(frozen=True)
class Kind:
    """What differs between results, years and ownership."""
    address: str
    listed: Callable[[bytes], list[Filing]]
    rows: Callable[..., list[dict[str, Any]]]
    state: str
    insert: str
    own: Callable[[bytes], list[Filing]] | None = None          # what else to read for a bank whose group file is silent on bad loans or capital


KINDS = {"results": Kind(API + "integrated-filing-results?type=Integrated%20Filing-%20Financials&page=1&size=60&symbol=", listed_results, result_rows, RESULTS_STATE, fi.FILINGS_SQL),
         "annual": Kind(API + "integrated-filing-results?type=Integrated%20Filing-%20Financials&page=1&size=60&symbol=", listed_years, year_rows, ANNUAL_STATE, fi.FILINGS_SQL, listed_own_years),
         "ownership": Kind(API + "corporate-share-holdings-master?index=equities&symbol=", listed_owners, owner_rows, OWNERS_STATE, fi.HOLDINGS_SQL)}


def load_company(kind: Kind, symbol: str, get: nfl.Get, state: State, now: datetime) -> tuple[list[dict[str, Any]], list[Filing]]:
    """(the new rows of one company, the filings they were read from). RuntimeError for an answer that may be different next time."""
    status, body = get(kind.address + urllib.parse.quote(symbol, safe=""))
    if status != 200:
        raise RuntimeError(f"the list answered {status}")

    def fetch(filings: Sequence[Filing]) -> list[tuple[Filing, bytes]]:
        """The files of the filings that are newer than the store."""
        read = []
        for f in filings:
            known = state.get((symbol, f.end, f.basis))
            if known and known[0] >= f.seen:
                continue
            status, xml = get(f.url)
            if status == 200:
                read.append((f, xml))
            elif nfl.RETRYABLE(status):
                raise RuntimeError(f"the filing of {f.end} answered {status}")
            else:
                log.warning("%s %s: the filing answered %s, skipped", symbol, f.end, status)
        return read
    filings = kind.listed(body)
    read, basis = fetch(filings), filings[0].basis if filings else ""

    def sales(basis: str) -> dict[date, float]:
        """The stored revenue of the company's periods on this basis."""
        return {end: v[1] for (s, end, b), v in state.items() if s == symbol and b == basis and v[1] is not None}
    rows = kind.rows(symbol, read, sales(basis), now) if read else []
    if kind.own:
        silent = {end for (s, end, b), v in state.items() if s == symbol and b == "consolidated" and v[2:] == (1,)} | {r["period_end"] for r in rows if _silent(r)}
        more = fetch([f for f in kind.own(body) if f.end in silent])
        rows, read = rows + kind.rows(symbol, more, sales("standalone"), now), read + more
    return rows, [f for f, _ in read]


def run(kind: Kind, symbols: Sequence[str], *, get: nfl.Get, repo: Any | None, dry_run: bool, now: datetime, deadline: float, clock: Callable[[], float] = time.monotonic) -> dict[str, Any]:
    """Every company once, those with nothing stored first. Counts only. One company's failure is logged and the run goes on; a database refusal or NSE refusing altogether stops it."""
    state: dict[tuple[str, date, str], tuple[Any, ...]] = {}
    if repo is not None:
        with repo.connect() as conn, conn.cursor() as cur:
            cur.execute(kind.state)
            state = {(s, end, basis): (seen or NEVER, *rest) for s, end, basis, seen, *rest in cur.fetchall()}
    have = {s for (s, _, _), v in state.items() if v[0] is not NEVER}
    out: dict[str, Any] = {"companies": len(symbols), "done": 0, "with_new_rows": 0, "failed": 0, "rows_offered": 0, "rows_new": 0, "judged": 0, "judged_unusable": 0, "dry_run": dry_run, "by_quarter": {}}
    for symbol in sorted(symbols, key=lambda s: (s in have, s)):
        if clock() >= deadline:
            out["stopped_at_deadline"] = True
            break
        try:
            rows, read = load_company(kind, symbol, get, state, now)
        except nfl.NseBlocked as exc:
            log.error("%s: %s; run stopped", symbol, exc)
            out["stopped_by_nse"] = True
            break
        except Exception as exc:          # one company must not cost the others
            log.error("%s: %s", symbol, exc if isinstance(exc, RuntimeError) else type(exc).__name__)
            out["failed"] += 1
            continue
        out["done"] += 1
        good = {(r.get("period_end") or r["quarter_end"], r.get("basis", ""), r["available_at"]) for r in rows}
        judged = [f for f in read if dry_run or now - f.seen <= RECENT]
        out["judged"] += len(judged)
        out["judged_unusable"] += sum((f.end, f.basis, f.seen) not in good for f in judged)
        out["with_new_rows"] += bool(rows)
        out["rows_offered"] += len(rows)
        for r in rows:
            end = str(r.get("period_end") or r.get("quarter_end"))
            out["by_quarter"][end] = out["by_quarter"].get(end, 0) + 1
        if rows and not dry_run:
            out["rows_new"] += fi.insert_rows(repo, kind.insert, rows)
    return out


def main(argv: Sequence[str] | None = None) -> int:
    """CLI: `results`, `annual` or `ownership`, `--symbols A,B`, `--max-minutes`, `--dry-run`. A real run needs DATABASE_URL. Exit 1 when NSE stopped it, the database refused a row, over a tenth of the companies failed, or over half of the judged files were unusable."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("what", choices=sorted(KINDS))
    parser.add_argument("--symbols", default="")
    parser.add_argument("--max-minutes", type=int, default=140)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    logging.getLogger("fundamental_ingest").setLevel(logging.WARNING)
    url = os.environ.get("DATABASE_URL", "")
    if not (url or args.dry_run):
        log.error("DATABASE_URL is required for a real run")
        return 2
    wanted = [s.strip().upper() for s in args.symbols.split(",") if s.strip()] or sorted(nse_industry.members())
    try:
        out = run(KINDS[args.what], wanted, get=nfl.make_get(ep.make_opener()), repo=None if args.dry_run else fl.Db(url), dry_run=args.dry_run, now=datetime.now(timezone.utc), deadline=time.monotonic() + args.max_minutes * 60)
    except nfl.NseBlocked as exc:
        log.error("%s", exc)
        return 1
    except Exception as exc:          # a database failure: its text could carry the address
        log.error("run stopped: %s", type(exc).__name__)
        return 1
    print(json.dumps(out, sort_keys=True))
    if out["judged"] >= MIN_JUDGED and out["judged_unusable"] * 2 > out["judged"]:
        log.error("%d of %d files could not be used: has NSE changed their form?", out["judged_unusable"], out["judged"])
        return 1
    return 1 if out.get("stopped_by_nse") or out["failed"] > 0.1 * max(1, out["done"] + out["failed"]) else 0


if __name__ == "__main__":
    sys.exit(main())
