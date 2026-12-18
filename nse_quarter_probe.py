"""Read-only probe: do NSE Quarterly results files and the Integrated Filing API carry a 12-month P&L? Prints structure only (record fields, context day-spans, rounding names), never a financial value. Manual, no writes."""
from __future__ import annotations

import json
import sys
import urllib.parse
from typing import Any, Callable

import exchange_probe as ep
import nse_fundamental_load as nl
import nse_xbrl

INTEGRATED = "https://www.nseindia.in/api/integrated-filing-results?index=equities&type={type}&symbol={symbol}&page=1&size=5"
INTEGRATED_TYPE = "Integrated Filing- Financials"   # spelled as NSE's page sends it
FILES_PER_SYMBOL = 6


def file_summary(record: dict[str, Any], get: Callable[[str], tuple[int | None, bytes]]) -> dict[str, Any]:
    """Structure of one record's XBRL file: status, whether it holds a 12-month P&L, the day-spans of its P&L contexts and its balance ratio."""
    end = nl.fiscal_end(record)
    status, body = get(record["xbrl"])
    out: dict[str, Any] = {"period_end": str(end), "format": record.get("format"), "consolidated": record.get("consolidated"), "status": status}
    if status == 200 and end:
        diag = nse_xbrl.diagnose(body, end)
        out.update(parsed=diag.get("parsed"), annual_pl=diag.get("annual_pl"), pl_day_spans=diag.get("pl_day_spans"), ratio=diag.get("ratio"), rounding=[r[1] if r[1] in nse_xbrl.CRORE_PER_UNIT else "unrecognised" for r in diag.get("roundings", [])][:2])   # only known unit names reach the log
    return out


def probe_symbol(symbol: str, get: Callable[[str], tuple[int | None, bytes]]) -> dict[str, Any]:
    """Quarterly-route and integrated-route findings for one symbol."""
    status, body = get(ep.results_url(symbol, "Quarterly"))
    records = [r for r in ep.records_of(body) if r.get("bank") == "N" and ep.nse_url(r.get("xbrl"))]
    quarterly = {"status": status, "shape": ep.describe(body) if status == 200 else None, "linked_records": len(records), "by_financial_year": ep.tally(records, "financialYear"),
                 "files": [file_summary(r, get) for r in records[:FILES_PER_SYMBOL]]}
    url = INTEGRATED.format(type=urllib.parse.quote(INTEGRATED_TYPE), symbol=urllib.parse.quote(symbol))
    istatus, ibody = get(url)
    return {"symbol": symbol, "quarterly": quarterly, "integrated": {"status": istatus, "shape": ep.describe(ibody) if istatus == 200 else None}}


def main(argv: list[str] | None = None) -> int:
    """Print the findings as JSON for the symbols given (default ABB,ACC); exit 0 whatever NSE answered. A symbol that fails (NSE refusing cookies, any error) is reported with the error text and the results already gathered are kept."""
    args = sys.argv[1:] if argv is None else argv
    symbols = [s.strip().upper() for s in (args[0] if args and args[0].strip() else "ABB,ACC").split(",") if s.strip()]
    out: list[dict[str, Any]] = []
    try:
        get = nl.make_get(ep.make_opener())
    except Exception as exc:   # noqa: BLE001 - NseBlocked or a network error: report, do not crash
        out = [{"symbol": s, "error": f"{type(exc).__name__}: {exc}"} for s in symbols]
    else:
        for symbol in symbols:
            try:
                out.append(probe_symbol(symbol, get))
            except Exception as exc:   # noqa: BLE001 - one symbol failing must not hide the others
                out.append({"symbol": symbol, "error": f"{type(exc).__name__}: {exc}"})
    print(json.dumps(out, indent=1, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
