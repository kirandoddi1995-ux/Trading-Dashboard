"""fund_nav: funds by name and their histories, from invented answers (no network)."""
import json
import urllib.error

import pytest

import fund_nav as fn


def test_a_search_puts_direct_growth_plans_first_and_says_when_it_was_cut():
    """Spaces and signs travel quoted; records without a number or a name are left out; the service sends 15 at most, so 15 may not be all."""
    asked = []

    def answer(records):
        """A service that sends these records."""
        return lambda url: asked.append(url) or json.dumps(records).encode()
    names = ["B Fund Regular Growth", "B Fund Direct IDCW", "B  Fund Direct Growth", "C Fund - DIRECT - growth", "A Fund Regular IDCW"]
    found, cut = fn.search("  b &  fund ", get=answer([{"schemeCode": i, "schemeName": n} for i, n in enumerate(names)] + [{"schemeCode": "x", "schemeName": "C"}, {"schemeCode": 9}, "text"]))
    assert list(found.items()) == [("2", "B Fund Direct Growth"), ("3", "C Fund - DIRECT - growth"), ("1", "B Fund Direct IDCW"), ("0", "B Fund Regular Growth"), ("4", "A Fund Regular IDCW")] and not cut and asked == [fn.BASE + "/search?q=b%20%26%20fund"]
    for n, was_cut in ((14, False), (15, True)):
        found, cut = fn.search("fund", get=answer([{"schemeCode": i, "schemeName": f"F{i}"} for i in range(n)]))
        assert len(found) == n and cut is was_cut
    assert fn.search("abc", get=answer([])) == ({}, False)


def test_answers_that_are_no_use_are_refused_in_words():
    """Two letters, text instead of JSON, an object for a list, a fund without a history, a number with letters: each a sentence, and the last two ask nothing or keep nothing."""
    for text, body, words in (("ab", b"[]", "at least 3 letters"), ("abc", b"<html>", "unreadable"), ("abc", b"{}", "unreadable")):
        with pytest.raises(fn.FundError, match=words):
            fn.search(text, get=lambda url, body=body: body)
    for code, body, words in (("1", b'{"data": []}', "no history"), ("1", b"[]", "no history"), ("1", b"x", "unreadable"), ("../1", b'{"data": [1]}', "only digits")):
        with pytest.raises(fn.FundError, match=words):
            fn.history(code, get=lambda url, body=body: body)
    assert fn.history("12", get=lambda url: b'{"data": [1]}' if url == fn.BASE + "/12" else b"") == b'{"data": [1]}'


def test_the_request_has_a_time_limit_a_size_limit_and_plain_errors(monkeypatch):
    """A 502, no network and a body over the limit become sentences without the address."""
    class Body:
        """An answer of `size` bytes."""
        def __init__(self, size):
            self.size = size

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, limit):
            """At most `limit` bytes."""
            return b"x" * min(self.size, limit)
    seen = []

    def opener(result):
        """An `urlopen` with this result."""
        def urlopen(request, timeout):
            """Notes the time limit, then answers or fails."""
            seen.append(timeout)
            if isinstance(result, Exception):
                raise result
            return result
        return urlopen
    for result, words in ((urllib.error.HTTPError("https://x", 502, "bad", {}, None), "answered 502"), (urllib.error.URLError("no route"), "did not answer .URLError."), (Body(fn.MAX_BYTES + 1), "too much")):
        monkeypatch.setattr(fn.urllib.request, "urlopen", opener(result))
        with pytest.raises(fn.FundError, match=words):
            fn.get("https://x")
    monkeypatch.setattr(fn.urllib.request, "urlopen", opener(Body(fn.MAX_BYTES)))
    assert len(fn.get("https://x")) == fn.MAX_BYTES and set(seen) == {fn.TIMEOUT}
