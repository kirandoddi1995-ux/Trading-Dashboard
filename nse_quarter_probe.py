"""Read-only probe: do NSE Quarterly results files and the Integrated Filing API carry a 12-month P&L? Prints structure only (record fields, context day-spans, rounding names), never a financial value. Manual, no writes."""
from __future__ import annotations

import json
import sys
import urllib.parse
from datetime import date
from typing import Any, Callable

import exchange_probe as ep
import nse_fundamental_load as nl
import nse_xbrl

INTEGRATED = "https://www.nseindia.in/api/integrated-filing-results?index=equities&type={type}&symbol={symbol}&page=1&size=5"
INTEGRATED_TYPE = "Integrated Filing- Financials"   # spelled as NSE's page sends it
FILES_PER_SYMBOL = 6


def spans(diag: dict[str, Any]) -> list[int]:
    """Distinct day-spans of the whole-entity contexts that hold revenue or PBT in a `diagnose` result, sorted ([] when none or undated)."""
    out: set[int] = set()
    for element in ("RevenueFromOperations", "ProfitBeforeTax"):
        for _ctx, start, end, _instant, dimensional in diag.get("where", {}).get(element, []):
            if not dimensional and start and end:
                out.add((date.fromisoformat(end) - date.fromisoformat(start)).days + 1)
    return sorted(out)


def file_summary(record: dict[str, Any], get: Callable[[str], tuple[int | None, bytes]]) -> dict[str, Any]:
    """Structure of one record's XBRL file: status, whether it holds a 12-month P&L, the day-spans of its P&L contexts and its balance ratio."""
    end = nl.fiscal_end(record)
    status, body = get(record["xbrl"])
    out: dict[str, Any] = {"period_end": str(end), "format": record.get("format"), "consolidated": record.get("consolidated"), "status": status}
    if status == 200 and end:
        diag = nse_xbrl.diagnose(body, end)
        out.update(parsed=diag.get("parsed"), annual_pl=diag.get("annual_pl"), pl_day_spans=spans(diag), ratio=diag.get("ratio"), rounding=[r[1] for r in diag.get("roundings", [])][:2])
    return out


def probe_symbol(symbol: str, get: Callable[[str], tuple[int | None, bytes]]) -> dict[str, Any]:
    """Quarterly-route and integrated-route findings for one symbol."""
    status, body = get(ep.results_url(symbol, "Quarterly"))
    records = [r for r in ep.records_of(body) if r.get("bank") == "N" and ep.nse_url(r.get("xbrl"))]
    quarterly = {"status": status, "linked_records": len(records), "by_financial_year": ep.tally(records, "financialYear"),
                 "files": [file_summary(r, get) for r in records[:FILES_PER_SYMBOL]]}
    url = INTEGRATED.format(type=urllib.parse.quote(INTEGRATED_TYPE), symbol=urllib.parse.quote(symbol))
    istatus, ibody = get(url)
    return {"symbol": symbol, "quarterly": quarterly, "integrated": {"status": istatus, "shape": ep.describe(ibody) if istatus == 200 else None}}


def main(argv: list[str] | None = None) -> int:
    """Print the findings as JSON for the symbols given (default ABB,ACC); exit 0 whatever NSE answered."""
    args = sys.argv[1:] if argv is None else argv
    symbols = [s.strip().upper() for s in (args[0] if args and args[0].strip() else "ABB,ACC").split(",") if s.strip()]
    get = nl.make_get(ep.make_opener())
    print(json.dumps([probe_symbol(s, get) for s in symbols], indent=1, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
