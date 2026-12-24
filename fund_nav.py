"""NAV histories of Indian mutual funds by name, from the free AMFI mirror api.mfapi.in (no key), for the fund page: nobody has to look for a file first.

Failure model (written before the code):
- The service is down, slow or answers something else: an error with one plain sentence, never a half history; the page's own upload still works.
- A search finds too much: the service sends SERVICE_SENDS names at most (seen 24 Dec 2026); a full answer is reported as cut. Direct growth plans come first.
- The text typed by the user goes into the address quoted, a scheme number only as digits.
- A closed fund answers with an old history: the page shows the last date of every fund.
`get` is the only network call; the figures are read by `mf_metrics.parse_bytes`, the same as an uploaded file.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

BASE = "https://api.mfapi.in/mf"
TIMEOUT, MAX_BYTES, SERVICE_SENDS, MIN_LETTERS = 15.0, 5_000_000, 15, 3
Get = Callable[[str], bytes]


class FundError(RuntimeError):
    """The fund service gave nothing usable; the text is safe to show."""


def get(url: str) -> bytes:
    """The body of one answer."""
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as answer:          # noqa: S310  a fixed https address
            body = answer.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as exc:
        raise FundError(f"the fund service answered {exc.code}") from None
    except (OSError, ValueError) as exc:
        raise FundError(f"the fund service did not answer ({type(exc).__name__})") from None
    if len(body) > MAX_BYTES:
        raise FundError("the fund service sent too much")
    return body


def _json(body: bytes) -> Any:
    """The parsed answer."""
    try:
        return json.loads(body)
    except ValueError:
        raise FundError("the fund service sent something unreadable") from None


def _order(name: str) -> tuple[bool, bool, str]:
    """Direct plans first, growth options first among them, then by name."""
    words = name.casefold()
    return "direct" not in words, "growth" not in words, words


def search(text: str, *, get: Get = get) -> tuple[dict[str, str], bool]:
    """({scheme number: name}, whether the service may have more) of the funds whose name holds the text."""
    text = " ".join(text.split())
    if len(text) < MIN_LETTERS:
        raise FundError(f"type at least {MIN_LETTERS} letters of the fund's name")
    found = _json(get(f"{BASE}/search?q={urllib.parse.quote(text)}"))
    if not isinstance(found, list):
        raise FundError("the fund service sent something unreadable")
    names = {str(f["schemeCode"]): " ".join(f["schemeName"].split()) for f in found if isinstance(f, dict) and str(f.get("schemeCode", "")).isdigit() and isinstance(f.get("schemeName"), str)}
    return {code: names[code] for code in sorted(names, key=lambda code: _order(names[code]))}, len(found) >= SERVICE_SENDS


def history(code: str, *, get: Get = get) -> bytes:
    """The whole NAV history of one scheme, as the service's JSON."""
    if not code.isdigit():
        raise FundError("a scheme number has only digits")
    body = get(f"{BASE}/{code}")
    answer = _json(body)
    if not isinstance(answer, dict) or not answer.get("data"):
        raise FundError("the fund service has no history for this fund")
    return body
