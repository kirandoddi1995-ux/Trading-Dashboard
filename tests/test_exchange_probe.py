import json
import signal
import urllib.error

import pytest

import exchange_probe as ep


class _Resp:
    """urlopen response stand-in usable as a context manager."""
    def __init__(self, body, status=200, ctype="application/json"):
        self._body, self.status = body, status
        self.headers = {"Content-Type": ctype}

    def read(self, n=-1):
        """The next `n` body bytes (all of them when n is negative)."""
        chunk, self._body = (self._body, b"") if n < 0 else (self._body[:n], self._body[n:])
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_describe_returns_field_names_never_values():
    """A list gives its record count and first record's fields; a dict with a list inside gives that key; plain dicts give keys; junk says 'not json'."""
    assert ep.describe(json.dumps([{"b": "SECRETVALUE", "a": 1}, {"a": 2}]).encode()) == {"records": 2, "fields": ["a", "b"]}
    assert ep.describe(json.dumps({"meta": 1, "data": [{"x": "v"}]}).encode()) == {"key": "data", "records": 1, "fields": ["x"]}
    assert ep.describe(json.dumps({"z": 1, "y": "SECRETVALUE"}).encode()) == {"keys": ["y", "z"]}
    assert ep.describe(b"<html>blocked</html>") == "not json" and ep.describe(b"[]") == {"records": 0, "fields": []} and ep.describe(b"3") == "int"
    assert ep.describe(b"[" * 100000 + b"]" * 100000) == "not json"
    assert "SECRETVALUE" not in json.dumps([ep.describe(json.dumps([{"a": "SECRETVALUE"}]).encode())])


def test_fetch_reports_success_http_errors_and_network_failures():
    """200 gives status, type, size and shape; an HTTP error gives its status and no shape; any other failure gives the error class; headers carry a browser agent and the referer."""
    seen = []

    def ok(request, timeout):
        """Record the request and answer JSON."""
        seen.append(request)
        return _Resp(b'[{"a": 1}]')
    got = ep.fetch(ok, "https://x.test/p?q=1", referer="https://x.test/")
    assert got == {"url": "https://x.test/p", "status": 200, "content_type": "application/json", "bytes": 10, "shape": {"records": 1, "fields": ["a"]}}
    assert seen[0].headers["User-agent"].startswith("Mozilla") and seen[0].headers["Referer"] == "https://x.test/"

    def denied(request, timeout):
        """Answer 403."""
        raise urllib.error.HTTPError("u", 403, "x", {"Content-Type": "text/html"}, None)
    assert ep.fetch(denied, "https://x.test/p")["status"] == 403 and ep.fetch(denied, "https://x.test/p")["shape"] is None

    def down(request, timeout):
        """Fail without an HTTP answer."""
        raise TimeoutError()
    assert ep.fetch(down, "https://x.test/p")["error"] == "TimeoutError"


def test_probe_checks_nse_and_bse_for_every_sample_and_main_prints_json(monkeypatch, capsys):
    """One home-page call, then per sample symbol one NSE and one BSE call; main prints the report as JSON and exits 0 whatever the exchanges said."""
    urls = []

    def opener(request, timeout):
        """Record the url and answer an empty list."""
        urls.append(request.full_url)
        return _Resp(b"[]")
    report = ep.probe(opener)
    assert len(urls) == 1 + 2 * len(ep.SAMPLES) and urls[0] == ep.NSE_HOME and len(report["nse"]) == len(report["bse"]) == len(ep.SAMPLES)
    assert [sym for sym, _ in ep.SAMPLES] == ["ABB", "ACC"]
    assert any("symbol=ABB" in u for u in urls) and any("scripcode=500002" in u for u in urls)
    monkeypatch.setattr(ep, "make_opener", lambda: opener)
    assert ep.main() == 0 and "nse_home" in json.loads(capsys.readouterr().out)


def test_make_opener_keeps_cookies_between_calls(monkeypatch):
    """The opener is built with a cookie processor so NSE's home-page cookies reach its API call."""
    built = {}

    class FakeDirector:
        """Records the handlers and opens nothing."""
        def open(self, request, timeout=None):
            """Return a marker."""
            return ("opened", request, timeout)
    monkeypatch.setattr(ep.urllib.request, "build_opener", lambda *handlers: built.update(handlers=handlers) or FakeDirector())
    call = ep.make_opener()
    assert any(isinstance(h, ep.urllib.request.HTTPCookieProcessor) for h in built["handlers"]) and call("req", 5) == ("opened", "req", 5)


def test_fetch_keeps_status_when_body_stalls_and_enforces_total_deadline_and_size_cap():
    """Headers are recorded before the body is read; a body read past the total deadline or over the size cap ends with an error but keeps status and type."""
    class Endless(_Resp):
        """A response that always has one more chunk."""
        def read(self, n=-1):
            """One full chunk, forever."""
            return b"x" * 10

    ticks = iter([0, 1, 2, 3, 100, 101])
    got = ep.fetch(lambda r, t: Endless(b""), "https://x.test/p", timeout=25, clock=lambda: next(ticks))
    assert got["error"] == "DeadlineExceeded" and got["status"] == 200 and got["content_type"] == "application/json" and got["shape"] is None and got["bytes"] == 30

    class Boom(_Resp):
        """A response whose body read fails after the headers."""
        def read(self, n=-1):
            """Fail like a socket timeout."""
            raise TimeoutError()
    stalled = ep.fetch(lambda r, t: Boom(b""), "https://x.test/p")
    assert stalled["error"] == "TimeoutError" and stalled["status"] == 200

    big = ep.fetch(lambda r, t: Endless(b""), "https://x.test/p", clock=lambda: 0)
    assert big["error"] == "TooLarge" and big["bytes"] > ep.MAX_BYTES and big["shape"] is None


@pytest.mark.skipif(not hasattr(signal, "setitimer"), reason="interval timers are Unix-only")
def test_hard_deadline_interrupts_a_blocked_read_and_restores_the_signal_handler():
    """A body read that blocks past the timeout is aborted by the alarm and reported as DeadlineExceeded (status kept); the previous SIGALRM handler is restored afterwards."""
    import time

    class Blocked(_Resp):
        """A response whose read hangs far longer than the deadline."""
        def read(self, n=-1):
            """Sleep well past the deadline."""
            time.sleep(10)
            return b""
    before = signal.getsignal(signal.SIGALRM)
    started = time.monotonic()
    got = ep.fetch(lambda r, t: Blocked(b""), "https://x.test/p", timeout=1)
    assert got["error"] == "DeadlineExceeded" and got["status"] == 200 and time.monotonic() - started < 5
    assert signal.getsignal(signal.SIGALRM) is before and signal.getitimer(signal.ITIMER_REAL)[0] == 0


@pytest.mark.skipif(not hasattr(signal, "setitimer"), reason="interval timers are Unix-only")
def test_hard_deadline_cancels_the_timer_when_the_request_finishes_in_time():
    """A fast request leaves no pending alarm behind that could fire later in unrelated code."""
    got = ep.fetch(lambda r, t: _Resp(b"[]"), "https://x.test/p", timeout=30)
    assert got["status"] == 200 and signal.getitimer(signal.ITIMER_REAL)[0] == 0
