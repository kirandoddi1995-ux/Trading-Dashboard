"""Read-only probe: can GitHub's servers fetch company financial results (and their XBRL files) from NSE without a login?

Findings so far: the NSE results API answers from GitHub (each record carries filingDate, broadCastDate and an XBRL link); BSE's API answers 403. This version checks, per sample
symbol (non-financial, bank, NBFC, insurer): the record metadata, how the records split by format/period, and whether the first XBRL file downloads and what its element names are.
It prints one short JSON report (status codes, sizes, field names, element names, record metadata). It never prints financial values, reads no secret, writes nothing and places
no orders. Run by the manual `exchange-probe` workflow; its output decides how the exchange-based fundamentals loader is built.
"""
from __future__ import annotations

import http.cookiejar
import contextlib
import json
import signal
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.parsers.expat
from typing import Any, Callable

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
NSE_DOMAINS = ("nseindia.in", "nseindia.com")   # NSE moved www.nseindia.com to www.nseindia.in (run 3 showed the 301); both are its own
NSE_HOME = "https://www.nseindia.in/"
NSE_RESULTS = "https://www.nseindia.in/api/corporates-financial-results?index=equities&symbol={symbol}"
TAG_LIMIT = 600   # element names printed for the chosen XBRL file (taxonomy names only), to map them to canonical lines
SAMPLES = ("ABB", "ACC", "HDFCBANK", "BAJFINANCE", "SBILIFE")
META_FIELDS = ("period", "relatingTo", "financialYear", "consolidated", "audited", "indAs", "bank", "format", "filingDate", "broadCastDate", "reInd", "oldNewFlag")
CHUNK = 65536
MAX_BYTES = 20_000_000              # the largest file read is the SPAN parameter zip, 10 MB


class DeadlineExceeded(Exception):
    """The whole request (connect, headers and body) ran past its total deadline."""


@contextlib.contextmanager
def hard_deadline(seconds: float):
    """Raise DeadlineExceeded inside the block after `seconds`, even if a socket read is blocked (SIGALRM, Linux main thread; elsewhere it does nothing and the chunk-loop deadline still applies)."""
    if not hasattr(signal, "setitimer"):
        yield
        return

    def fire(signum, frame):
        """Signal handler: abort the blocked call."""
        raise DeadlineExceeded()
    try:
        old = signal.signal(signal.SIGALRM, fire)
    except ValueError:   # not the main thread
        yield
        return
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old)


Opener = Callable[[urllib.request.Request, int], Any]


class NseOnlyRedirects(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only when it stays on https nseindia.in or nseindia.com; any other target ends the request with the 3xx answer (so a response can never steer the probe to another host)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        """Return the redirected request for an NSE https target, otherwise None (urllib then raises the original HTTPError)."""
        if not nse_url(newurl):
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def make_opener() -> Opener:
    """A urlopen-like callable that keeps cookies between calls (NSE refuses an API call without the cookies its home page sets) and follows redirects only within NSE's own domains (nseindia.in, nseindia.com)."""
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar), NseOnlyRedirects())
    return lambda request, timeout: opener.open(request, timeout=timeout)


def fetch(opener: Opener, url: str, *, referer: str | None = None, timeout: int = 25, clock: Callable[[], float] = time.monotonic, keep_body: bool = False) -> dict[str, Any]:
    """GET `url`; return {status, content_type, bytes, shape} where `shape` describes JSON (top-level keys or the first record's keys) and nothing else of the body.

    Status and content type are recorded as soon as the headers arrive, so a body that stalls still leaves connectivity evidence. The body is read in chunks against a total
    deadline of `timeout` seconds (urllib's own timeout only bounds each blocking read) and capped at MAX_BYTES; either limit ends the read and is reported as `error`."""
    headers = {"User-Agent": UA, "Accept": "application/json, text/plain, */*", "Accept-Language": "en-US,en;q=0.9"}
    if referer:
        headers["Referer"] = referer
    out: dict[str, Any] = {"url": url.split("?")[0], "status": None, "content_type": None, "bytes": 0, "shape": None}
    deadline = clock() + timeout
    try:
        with hard_deadline(timeout), opener(urllib.request.Request(url, headers=headers), timeout) as response:
            out.update(status=response.status, content_type=response.headers.get("Content-Type"))
            chunks: list[bytes] = []
            while True:
                if clock() > deadline:
                    out["error"] = "DeadlineExceeded"
                    return out
                chunk = response.read(CHUNK)
                if not chunk:
                    break
                chunks.append(chunk)
                out["bytes"] += len(chunk)
                if out["bytes"] > MAX_BYTES:
                    out["error"] = "TooLarge"
                    return out
    except urllib.error.HTTPError as exc:
        out.update(status=exc.code, content_type=exc.headers.get("Content-Type") if exc.headers else None)
        if exc.headers and exc.headers.get("Location"):
            out["redirect_to"] = where(urllib.parse.urljoin(url, exc.headers.get("Location")))   # a refused or unfollowed redirect: show where it pointed
        return out
    except Exception as exc:   # noqa: BLE001 - the probe must report every failure, not stop
        out["error"] = type(exc).__name__
        return out
    body = b"".join(chunks)
    out["shape"] = describe(body)
    if keep_body:
        out["body"] = body
    return out


def describe(body: bytes) -> Any:
    """Field names of a JSON body (first record when it is a list or has a list inside); 'not json' otherwise. Values are never returned."""
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):   # deeply nested JSON must not stop the probe
        return "not json"
    if isinstance(data, list):
        return {"records": len(data), "fields": sorted(data[0]) if data and isinstance(data[0], dict) else []}
    if isinstance(data, dict):
        for key, value in data.items():
            if isinstance(value, list) and value and isinstance(value[0], dict):
                return {"key": key, "records": len(value), "fields": sorted(value[0])}
        return {"keys": sorted(data)[:30]}
    return type(data).__name__


def describe_xml(body: bytes, limit: int = 40) -> Any:
    """Element names of an XBRL/XML body (root, distinct count, first `limit` distinct names in document order); 'zip' or 'not xml' otherwise. Values are never returned.

    Uses expat (so comments, CDATA and UTF-16 are handled as XML) and refuses a DOCTYPE, which closes entity-expansion tricks; a document that breaks off after its root still reports what was read."""
    if body[:2] == b"PK":
        return "zip"
    names: list[str] = []

    def refuse_doctype(*_args):
        """A DOCTYPE has no place in an XBRL instance; abort instead of expanding anything."""
        raise xml.parsers.expat.ExpatError("doctype refused")
    parser = xml.parsers.expat.ParserCreate()
    parser.StartElementHandler = lambda name, attrs: names.append(name)
    parser.StartDoctypeDeclHandler = refuse_doctype
    try:
        parser.Parse(body[:MAX_BYTES], True)
    except xml.parsers.expat.ExpatError:
        pass   # keep the names read before the break; none means not XML
    if not names:
        return "not xml"
    distinct = list(dict.fromkeys(names))
    return {"root": names[0], "distinct_tags": len(distinct), "first_tags": distinct[:limit]}


def where(url: str) -> dict[str, str]:
    """Scheme, host and path (with any ;params) of an absolute URL (never the query string, which may carry tokens) for the report; {'unparsable': 'yes'} when it cannot be parsed."""
    try:
        parts = urllib.parse.urlsplit(url)
        return {"scheme": parts.scheme, "host": parts.hostname or "", "path": parts.path[:120]}
    except ValueError:
        return {"unparsable": "yes"}


def nse_url(url: Any) -> bool:
    """True only for an https URL on NSE's own domains, nseindia.in or nseindia.com (the probe follows no other host, whatever a response says)."""
    if not isinstance(url, str):
        return False
    try:
        parts = urllib.parse.urlparse(url)
        host = parts.hostname or ""
    except ValueError:   # e.g. 'https://[' in a malformed record
        return False
    return parts.scheme == "https" and any(host == d or host.endswith("." + d) for d in NSE_DOMAINS)


def tally(records: list[dict[str, Any]], field: str) -> dict[str, int]:
    """How many records carry each value of `field` (public metadata such as period or format, never financial values)."""
    counts: dict[str, int] = {}
    for record in records:
        key = str(record.get(field))
        counts[key] = counts.get(key, 0) + 1
    return counts


def results_url(symbol: str, period: str | None = "Annual") -> str:
    """NSE results-API URL for a symbol; `period` None leaves the parameter out."""
    return NSE_RESULTS.format(symbol=urllib.parse.quote(symbol)) + (f"&period={urllib.parse.quote(period)}" if period else "")


def records_of(body: bytes) -> list[dict[str, Any]]:
    """The dict records of a results-API JSON body; [] for anything else."""
    try:
        data = json.loads(body) if body else []
    except (ValueError, RecursionError):
        return []
    return [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []


def choose_record(records: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The record whose XBRL to download: first New-format Consolidated one with an NSE link, else the first record with an NSE link, else None."""
    linked = [r for r in records if nse_url(r.get("xbrl"))]
    return next((r for r in linked if r.get("format") == "New" and r.get("consolidated") == "Consolidated"), linked[0] if linked else None)


def probe_symbol(opener: Opener, symbol: str) -> dict[str, Any]:
    """Annual results-API call for one symbol, then metadata, splits and the chosen XBRL file's element names; a symbol with no annual records is retried with Quarterly and with no period."""
    got = fetch(opener, results_url(symbol), referer=NSE_HOME, keep_body=True)
    body = got.pop("body", b"")
    out: dict[str, Any] = dict(got, symbol=symbol)
    records = records_of(body)
    out["records"] = len(records)
    out["sample"] = [{k: r.get(k) for k in META_FIELDS} for r in records[:3]]
    out["splits"] = {field: tally(records, field) for field in ("format", "period", "consolidated", "bank", "indAs")}
    out["xbrl_links"] = sum(1 for r in records if nse_url(r.get("xbrl")))
    if not records:
        variants: dict[str, Any] = {}
        for label, period in (("Quarterly", "Quarterly"), ("no_period", None)):
            alt = fetch(opener, results_url(symbol, period), referer=NSE_HOME, keep_body=True)
            alt_records = records_of(alt.pop("body", b""))
            variants[label] = {"status": alt.get("status"), "records": len(alt_records), "sample": [{k: r.get(k) for k in META_FIELDS} for r in alt_records[:2]]}
        out["variants"] = variants
    chosen = choose_record(records)
    if chosen:
        first = chosen["xbrl"]
        xml = fetch(opener, first, referer=NSE_HOME, keep_body=True)
        xml_body = xml.pop("body", b"")
        out["chosen"] = {k: chosen.get(k) for k in META_FIELDS}
        out["xbrl_fetch"] = dict(xml, host=urllib.parse.urlparse(first).hostname, extension=first.rsplit(".", 1)[-1][:6], structure=describe_xml(xml_body, TAG_LIMIT) if xml_body else None)
    return out


def probe(opener: Opener) -> dict[str, Any]:
    """Run every check: prime cookies on the NSE home page, then probe each sample symbol."""
    return {"nse_home": fetch(opener, NSE_HOME), "nse": [probe_symbol(opener, symbol) for symbol in SAMPLES]}


def coverage() -> dict[str, Any]:
    """Which years NSE answers for company news and quarterly results: counts, field names and times only."""
    opener = make_opener()
    out: dict[str, Any] = {"home": fetch(opener, NSE_HOME).get("status")}

    def ask(name: str, path: str, stamps: tuple[str, ...]) -> None:
        """One address: how many records, how many stocks, first and last time."""
        got = fetch(opener, "https://www.nseindia.in/api/" + path, referer=NSE_HOME, timeout=60, keep_body=True)
        body = got.pop("body", b"")
        try:
            data = json.loads(body) if body else []
        except ValueError:
            data = []
        records = data if isinstance(data, list) else data.get("data") or []
        times = {k: sorted(str(r.get(k)) for r in records) for k in stamps}
        out[name] = {"status": got.get("status"), "error": got.get("error"), "bytes": got.get("bytes"), "records": len(records), "stocks": len({r.get("symbol") for r in records}),
                     "fields": sorted(records[0]) if records else [], "sample": {k: [v[0], v[-1]] for k, v in times.items() if v},
                     "kinds": sorted(tally(records, "desc").items(), key=lambda x: -x[1])[:25] if records and "desc" in records[0] else None}
        time.sleep(2)
    ask("news full week 2022", "corporate-announcements?index=equities&from_date=07-02-2022&to_date=13-02-2022", ("an_dt", "exchdisstime"))
    ask("news full week 2026", "corporate-announcements?index=equities&from_date=09-11-2026&to_date=15-11-2026", ("an_dt", "exchdisstime"))
    for year in (2016, 2019, 2022, 2025):
        ask(f"actions {year}", f"corporates-corporateActions?index=equities&from_date=01-01-{year}&to_date=30-06-{year}", ("exDate", "isin", "subject"))
        ask(f"results season {year}", f"corporates-financial-results?index=equities&period=Quarterly&from_date=01-05-{year}&to_date=31-05-{year}", ("broadCastDate", "filingDate", "toDate"))
    import zipfile, io
    for url in ("https://nsearchives.nseindia.com/content/historical/EQUITIES/2016/JAN/cm04JAN2016bhav.csv.zip", "https://nsearchives.nseindia.com/content/historical/EQUITIES/2024/JUN/cm03JUN2024bhav.csv.zip",
                "https://nsearchives.nseindia.com/content/historical/DERIVATIVES/2016/JAN/fo04JAN2016bhav.csv.zip", "https://nsearchives.nseindia.com/content/historical/DERIVATIVES/2024/JUN/fo03JUN2024bhav.csv.zip",
                "https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_20240708_F_0000.csv.zip", "https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_20240102_F_0000.csv.zip",
                "https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_04012016.csv", "https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_02012020.csv",
                "https://nsearchives.nseindia.com/content/indices/ind_close_all_04012016.csv", "https://nsearchives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_20240102_F_0000.csv.zip"):
        got = fetch(opener, url, referer=NSE_HOME, timeout=60, keep_body=True)
        body = got.pop("body", b"")
        try:
            text = zipfile.ZipFile(io.BytesIO(body)).read(zipfile.ZipFile(io.BytesIO(body)).namelist()[0]).decode() if body[:2] == b"PK" else body.decode("utf-8", "replace")
        except Exception as exc:
            text = type(exc).__name__
        out[url.split("/content/")[1]] = {"status": got.get("status"), "error": got.get("error"), "bytes": len(body), "lines": text.count("\n"), "header": text[:400].splitlines()[0] if text else None}
        time.sleep(1)
    return out


def main() -> int:
    """Print the coverage report."""
    print(json.dumps(coverage(), indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
