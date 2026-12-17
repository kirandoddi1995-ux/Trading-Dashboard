"""Read-only probe: can GitHub's servers fetch company financial results from NSE and BSE without a login?

Prints one short JSON report (status codes, content types, sizes, the first record's field names). It never prints response bodies in full, reads no
secret, writes nothing and places no orders. Run by the manual `exchange-probe` workflow; its output decides whether an exchange-based loader is worth building.
"""
from __future__ import annotations

import http.cookiejar
import contextlib
import json
import signal
import sys
import time
import urllib.error
import urllib.request
from typing import Any, Callable

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
NSE_HOME = "https://www.nseindia.com/"
NSE_RESULTS = "https://www.nseindia.com/api/corporates-financial-results?index=equities&symbol={symbol}&period=Annual"
BSE_RESULTS = "https://api.bseindia.com/BseIndiaAPI/api/Corpfiling_Results/w?scripcode={code}&Type=A"
SAMPLES = (("ABB", "500002"), ("ACC", "500410"))
CHUNK = 65536
MAX_BYTES = 5_000_000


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


def make_opener() -> Opener:
    """A urlopen-like callable that keeps cookies between calls (NSE refuses an API call without the cookies its home page sets)."""
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    return lambda request, timeout: opener.open(request, timeout=timeout)


def fetch(opener: Opener, url: str, *, referer: str | None = None, timeout: int = 25, clock: Callable[[], float] = time.monotonic) -> dict[str, Any]:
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
        return out
    except Exception as exc:   # noqa: BLE001 - the probe must report every failure, not stop
        out["error"] = type(exc).__name__
        return out
    out["shape"] = describe(b"".join(chunks))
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


def probe(opener: Opener) -> dict[str, Any]:
    """Run every check: NSE (prime cookies, then the results API per sample symbol) and BSE (results API per sample scrip code)."""
    report: dict[str, Any] = {"nse_home": fetch(opener, NSE_HOME), "nse": [], "bse": []}
    for symbol, code in SAMPLES:
        report["nse"].append(dict(fetch(opener, NSE_RESULTS.format(symbol=symbol), referer=NSE_HOME), symbol=symbol))
        report["bse"].append(dict(fetch(opener, BSE_RESULTS.format(code=code), referer="https://www.bseindia.com/"), symbol=symbol))
    return report


def main() -> int:
    """Print the report as JSON; exit 0 whatever the exchanges answered (the answers are the result)."""
    print(json.dumps(probe(make_opener()), indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
