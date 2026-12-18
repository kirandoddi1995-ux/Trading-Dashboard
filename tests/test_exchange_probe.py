import json
import signal
import urllib.error
import urllib.parse
import urllib.request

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


def _opener(routes, urls):
    """A fake opener: answers each URL from `routes` (404 when absent) and records the URLs asked."""
    def opener(request, timeout):
        """Record the URL and answer from the table."""
        urls.append(request.full_url)
        for key, body in routes.items():
            if key in request.full_url:
                return _Resp(body)
        raise urllib.error.HTTPError(request.full_url, 404, "x", {"Content-Type": "text/html"}, None)
    return opener


def test_describe_xml_returns_element_names_only():
    """Root, distinct count and first element names in document order; comments and CDATA are not elements; UTF-16 works; a DOCTYPE is refused; zip and junk are named; values never appear; capped at 40."""
    got = ep.describe_xml(b"<xbrli:xbrl xmlns:xbrli='u' xmlns:in='v'><in:Revenue>SECRET123</in:Revenue><in:Revenue/><in:Profit/></xbrli:xbrl>")
    assert got == {"root": "xbrli:xbrl", "distinct_tags": 3, "first_tags": ["xbrli:xbrl", "in:Revenue", "in:Profit"]}
    assert "SECRET123" not in json.dumps(got)
    assert ep.describe_xml(b"<!-- <fake/> --><r><item><![CDATA[<bogus/>]]></item></r>") == {"root": "r", "distinct_tags": 2, "first_tags": ["r", "item"]}
    assert ep.describe_xml("<r><item/></r>".encode("utf-16"))["first_tags"] == ["r", "item"]
    assert ep.describe_xml(b'<!DOCTYPE r [<!ENTITY a "x">]><r>&a;</r>') == "not xml"
    assert ep.describe_xml(b"<r><a/><b>") == {"root": "r", "distinct_tags": 3, "first_tags": ["r", "a", "b"]}
    assert ep.describe_xml(b"PK\x03\x04zipdata") == "zip" and ep.describe_xml(b"plain text") == "not xml"
    many = ep.describe_xml(("<r>" + "".join(f"<t{i}/>" for i in range(60)) + "</r>").encode())
    assert many["distinct_tags"] == 61 and len(many["first_tags"]) == 40


def test_nse_url_accepts_only_https_nseindia_hosts():
    """Archive and www hosts pass; other schemes, look-alike hosts and non-strings do not."""
    assert ep.nse_url("https://www.nseindia.in/a.xml") and ep.nse_url("https://nseindia.in/a.xml") and ep.nse_url("https://nsearchives.nseindia.in/a.xml")
    assert not ep.nse_url("https://evilnseindia.in/a.xml") and not ep.nse_url("https://nseindia.in.evil.com/a.xml") and not ep.nse_url("http://www.nseindia.in/a.xml")
    assert ep.nse_url("https://www.nseindia.com/a.xml") and ep.nse_url("https://nseindia.com/a.xml") and ep.nse_url("https://nsearchives.nseindia.com/a.xml")
    assert not ep.nse_url("http://www.nseindia.com/a.xml") and not ep.nse_url("https://evilnseindia.com/a.xml")
    assert not ep.nse_url("https://nseindia.com.evil.com/a.xml") and not ep.nse_url(None) and not ep.nse_url("-")
    assert ep.nse_url("https://[") is False   # a malformed link must not abort the report


def test_tally_counts_values_of_one_field():
    """Each distinct value of the field is counted, missing values count as 'None'."""
    assert ep.tally([{"f": "a"}, {"f": "a"}, {"f": "b"}, {}], "f") == {"a": 2, "b": 1, "None": 1}


def test_probe_symbol_reports_metadata_splits_and_first_xbrl_structure():
    """Sample metadata (3 records), splits, the count of NSE XBRL links, and a fetch of the FIRST NSE link only; foreign hosts are never followed."""
    records = [{"symbol": "X", "xbrl": "https://evil.example.com/a.xml", "period": "Annual", "format": "Old", "filingDate": "01-May-2026", "revenue": "SECRET9"},
               {"symbol": "X", "xbrl": "https://nsearchives.nseindia.com/a.xml", "period": "Annual", "format": "New", "filingDate": "02-May-2026"},
               {"symbol": "X", "xbrl": "https://nsearchives.nseindia.com/b.xml", "period": "Quarterly", "format": "New"},
               {"symbol": "X", "xbrl": "-", "period": "Annual", "format": "New"}]
    urls = []
    opener = _opener({"corporates-financial-results": json.dumps(records).encode(), "nsearchives.nseindia.com/a.xml": b"<r><in:Revenue/></r>"}, urls)
    got = ep.probe_symbol(opener, "X")
    assert got["records"] == 4 and got["status"] == 200 and "body" not in got and len(got["sample"]) == 3
    assert got["sample"][0] == {k: records[0].get(k) for k in ep.META_FIELDS} and "SECRET9" not in json.dumps(got)
    assert got["splits"]["period"] == {"Annual": 3, "Quarterly": 1} and got["splits"]["format"] == {"Old": 1, "New": 3}
    assert got["xbrl_links"] == 2
    xml = got["xbrl_fetch"]
    assert xml["status"] == 200 and xml["host"] == "nsearchives.nseindia.com" and xml["extension"] == "xml" and "body" not in xml
    assert xml["structure"] == {"root": "r", "distinct_tags": 2, "first_tags": ["r", "in:Revenue"]}
    asked = [urllib.parse.urlparse(u).hostname for u in urls]
    assert "evil.example.com" not in asked and asked.count("nsearchives.nseindia.com") == 1


def test_probe_symbol_handles_unusable_answers():
    """A non-JSON or non-list body gives zero records and no XBRL fetch; an HTTP error keeps its status."""
    urls = []
    assert ep.probe_symbol(_opener({"corporates-financial-results": b"<html>"}, urls), "X")["records"] == 0
    assert ep.probe_symbol(_opener({"corporates-financial-results": b'{"a": 1}'}, urls), "X")["records"] == 0
    got = ep.probe_symbol(_opener({}, urls), "X")
    assert got["status"] == 404 and got["records"] == 0 and "xbrl_fetch" not in got


def test_probe_primes_cookies_then_probes_each_symbol_and_main_prints_json(monkeypatch, capsys):
    """Home page first, then one results call per sample symbol; main prints the report as JSON and exits 0 whatever the exchanges said."""
    urls = []
    opener = _opener({"corporates-financial-results": b"[]", ep.NSE_HOME: b"<html>"}, urls)
    report = ep.probe(opener)
    assert urls[0] == ep.NSE_HOME and len(report["nse"]) == len(ep.SAMPLES) == 5 and "bse" not in report
    assert {"ABB", "HDFCBANK", "BAJFINANCE", "SBILIFE"} <= set(ep.SAMPLES) and [r["symbol"] for r in report["nse"]] == list(ep.SAMPLES)
    for n, sym in enumerate(ep.SAMPLES):   # no records -> Annual, then Quarterly, then no period
        annual, quarterly, bare = urls[1 + 3 * n: 4 + 3 * n]
        assert f"symbol={sym}&period=Annual" in annual and f"symbol={sym}&period=Quarterly" in quarterly and f"symbol={sym}" in bare and "period" not in bare
    assert all("variants" in r for r in report["nse"])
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


def test_redirects_are_followed_only_inside_nseindia_com():
    """An NSE https redirect target yields a new request; any other host or scheme yields None, so urllib reports the 3xx instead of fetching it; make_opener installs the handler."""
    handler = ep.NseOnlyRedirects()
    req = urllib.request.Request("https://www.nseindia.com/a")
    ok = handler.redirect_request(req, None, 302, "Found", {}, "https://nsearchives.nseindia.com/b.xml")
    assert ok is not None and ok.full_url == "https://nsearchives.nseindia.com/b.xml"
    moved = handler.redirect_request(req, None, 301, "Moved", {}, "https://www.nseindia.in/api/x")   # the real move of NSE's site to .in
    assert moved is not None and moved.full_url == "https://www.nseindia.in/api/x"
    for bad in ("https://evil.example.com/x", "http://www.nseindia.com/x", "https://nseindia.com.evil.com/x", "file:///etc/passwd"):
        assert handler.redirect_request(req, None, 302, "Found", {}, bad) is None
    seen = {}
    real = urllib.request.build_opener
    try:
        urllib.request.build_opener = lambda *h: seen.setdefault("h", h) and real(*h)
        ep.make_opener()
    finally:
        urllib.request.build_opener = real
    assert any(isinstance(h, ep.NseOnlyRedirects) for h in seen["h"])


def test_where_reports_scheme_host_and_path_without_the_query():
    """The report shows where a redirect pointed but never its query string; bad URLs are marked, not raised."""
    assert ep.where("https://www.nseindia.com/api/x?token=SECRET&a=1") == {"scheme": "https", "host": "www.nseindia.com", "path": "/api/x"}
    assert ep.where("https://[") == {"unparsable": "yes"}
    assert ep.where("https://other.test/a;v=1?x=2")["path"] == "/a;v=1"
    assert "SECRET" not in json.dumps(ep.where("https://h.test/p?token=SECRET"))


def test_fetch_reports_where_a_3xx_pointed():
    """An unfollowed redirect keeps its status and adds redirect_to (host and path only); an HTTP error without Location adds nothing."""
    def moved(request, timeout):
        """Answer 301 with a Location header."""
        raise urllib.error.HTTPError("u", 301, "x", {"Location": "https://other.test/a/b?secret=1", "Content-Type": "text/html"}, None)
    got = ep.fetch(moved, "https://x.test/p")
    assert got["status"] == 301 and got["redirect_to"] == {"scheme": "https", "host": "other.test", "path": "/a/b"}

    def gone(request, timeout):
        """Answer 404 without Location."""
        raise urllib.error.HTTPError("u", 404, "x", {"Content-Type": "text/html"}, None)
    assert "redirect_to" not in ep.fetch(gone, "https://x.test/p")


def test_fetch_resolves_a_relative_location_against_the_request_url():
    """A relative Location (e.g. a redirect loop to /loop) is reported with the host of the URL that supplied it."""
    def loop(request, timeout):
        """Answer 301 with a relative Location."""
        raise urllib.error.HTTPError("u", 301, "x", {"Location": "/loop?a=1", "Content-Type": "text/html"}, None)
    assert ep.fetch(loop, "https://www.nseindia.com/api/x?s=1")["redirect_to"] == {"scheme": "https", "host": "www.nseindia.com", "path": "/loop"}


def test_probe_starts_on_the_current_nse_domain():
    """Home page and results API are on nseindia.in (where NSE's site now lives), and both pass the probe's own host check."""
    assert urllib.parse.urlparse(ep.NSE_HOME).hostname == "www.nseindia.in"
    assert urllib.parse.urlparse(ep.results_url("X")).hostname == "www.nseindia.in"
    assert ep.nse_url(ep.NSE_HOME) and ep.nse_url(ep.results_url("X"))


def test_results_url_encodes_symbol_and_period_and_can_omit_period():
    """The symbol and period are URL-quoted; period None leaves the parameter out."""
    assert ep.results_url("M&M").endswith("symbol=M%26M&period=Annual")
    assert ep.results_url("X", "Quarterly").endswith("symbol=X&period=Quarterly") and "period" not in ep.results_url("X", None)


def test_records_of_accepts_only_a_list_of_dicts():
    """Dict records of a JSON list are returned; objects, junk and empty bodies give []."""
    assert ep.records_of(b'[{"a": 1}, 3, "x"]') == [{"a": 1}] and ep.records_of(b'{"a": 1}') == [] and ep.records_of(b"<html>") == [] and ep.records_of(b"") == []


def test_choose_record_prefers_new_consolidated_then_any_nse_link():
    """The New-format Consolidated record with an NSE link wins; otherwise the first NSE-linked record; None without links."""
    nse = "https://nsearchives.nseindia.in/x.xml"
    a = {"xbrl": nse, "format": "Old", "consolidated": "Consolidated"}
    b = {"xbrl": nse, "format": "New", "consolidated": "Non-Consolidated"}
    c = {"xbrl": nse, "format": "New", "consolidated": "Consolidated"}
    d = {"xbrl": "https://evil.example.com/x.xml", "format": "New", "consolidated": "Consolidated"}
    assert ep.choose_record([a, b, d, c]) is c and ep.choose_record([a, b]) is a and ep.choose_record([d, {"xbrl": "-"}]) is None and ep.choose_record([]) is None


def test_probe_symbol_prints_full_tag_list_of_the_chosen_file_and_retries_empty_symbols():
    """The chosen record's XBRL names are listed up to TAG_LIMIT (not 40); a symbol with no annual records gets Quarterly and no-period variants reported with counts."""
    nse = "https://nsearchives.nseindia.in/c.xml"
    records = [{"xbrl": nse, "format": "New", "consolidated": "Consolidated", "period": "Annual"}]
    tags = "<r>" + "".join(f"<t{i}/>" for i in range(100)) + "</r>"
    urls = []
    got = ep.probe_symbol(_opener({"symbol=X&period=Annual": json.dumps(records).encode(), "c.xml": tags.encode()}, urls), "X")
    assert len(got["xbrl_fetch"]["structure"]["first_tags"]) == 101 and got["chosen"]["format"] == "New" and "variants" not in got
    empty = ep.probe_symbol(_opener({"period=Quarterly": b'[{"period": "Quarterly", "format": "New"}]', "symbol=Z": b"[]"}, []), "Z")
    assert empty["records"] == 0 and empty["variants"]["Quarterly"]["records"] == 1 and empty["variants"]["no_period"]["records"] == 0 and "xbrl_fetch" not in empty


def test_results_url_quotes_period_and_records_of_survives_non_list_json():
    """A period with a space or ampersand is quoted; JSON null, numbers and strings give [] instead of raising."""
    assert ep.results_url("X", "A B&C").endswith("&period=A%20B%26C")
    assert ep.records_of(b"null") == [] and ep.records_of(b"3") == [] and ep.records_of(b'"x"') == []
