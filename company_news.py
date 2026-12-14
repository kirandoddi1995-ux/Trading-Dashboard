"""Recent headlines for a stock (Google News RSS, India edition), tagged RESULTS / POLICY / NEWS.

A reason-not-to-enter display, never a buy signal: a RESULTS headline in the last RECENT_DAYS days means the
price may still be settling after results (flag RECENT_RESULTS); a POLICY headline in that window means a
government or regulator decision is in play (flag RECENT_POLICY). Tags are keyword rules on the headline
(market-lab sx/news.py), so they miss and mislabel some; the headlines are shown so Kiran can judge.

Public RSS read with a plain request: no browser impersonation, no scraping of NSE's site. Any failure reads
as "unavailable", never as "no flag". Results calendars and quarterly numbers are NOT here: NSE's website
APIs sit behind an anti-bot wall, and our licensed source (Upstox) does not carry filings; a licensed
fundamentals feed would be needed for those.
"""
from __future__ import annotations

import datetime as dt
import re
import pyexpat
import urllib.parse
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

from news_sentiment import annotate, summarise

RESULTS = re.compile(r"\b(q[1-4]|quarter(ly)?|results?|profit|earnings|revenue|ebitda|net income|fy2\d)\b", re.I)
POLICY = re.compile(r"\b(rbi|sebi|government|govt|ministry|policy|budget|tariff|gst|duty|cabinet|regulat\w*|ban|"
                    r"subsid\w*|export curb|minister)\b", re.I)
DAYS = 30
RECENT_DAYS = 3
LIMIT = 15
MAX_BYTES = 2_000_000   # a Google News RSS page is ~50-200 kB; anything this big is not a feed
SUFFIX = re.compile(r"[\s,.]+(limited|ltd)\.?\s*$", re.I)   # only a trailing Ltd / Limited: "Corporation",
                                                             # "Industries" are part of how headlines name a company


def tag(title: str) -> str:
    """RESULTS, POLICY or NEWS from keywords in the headline (results first)."""
    return "RESULTS" if RESULTS.search(title) else "POLICY" if POLICY.search(title) else "NEWS"


def url(company: str, symbol: str) -> str:
    """The Google News RSS search for the company's short name or its NSE symbol, last DAYS days."""
    short = " ".join(SUFFIX.sub("", company or symbol).split()).strip(" .,") or symbol
    query = f'"{short}" OR {symbol} when:{DAYS}d'
    return "https://news.google.com/rss/search?q=" + urllib.parse.quote(query) + "&hl=en-IN&gl=IN&ceid=IN:en"


def _refuse_dtd(*_args) -> None:
    raise ValueError("XML with a DTD is refused")


def parse(xml_text: str | bytes, now: dt.datetime) -> list[dict]:
    """RSS items -> newest first, duplicates (same headline start) and items older than DAYS dropped.
    Raises on a document that is not RSS (a block page is not 'no news') or that carries a DTD."""
    guard = pyexpat.ParserCreate()   # RSS needs no DTD: refusing one blocks entity expansion on any Expat version
    guard.StartDoctypeDeclHandler = _refuse_dtd
    guard.Parse(xml_text, True)
    root = ET.fromstring(xml_text)
    if root.tag != "rss":
        raise ValueError("not an RSS document")
    items, seen = [], set()
    for item in root.iter("item"):
        source, title = item.findtext("source", ""), item.findtext("title", "")
        if source and title.endswith(" - " + source):
            title = title[: -len(source) - 3]
        try:
            published = parsedate_to_datetime(item.findtext("pubDate", ""))
        except (TypeError, ValueError):
            continue
        key = title.lower()[:60]
        if not title or key in seen or published.tzinfo is None or now - published > dt.timedelta(days=DAYS):
            continue
        seen.add(key)
        items.append({"time": published, "title": title, "source": source, "link": item.findtext("link", ""),
                      "tag": tag(title)})
    return annotate(sorted(items, key=lambda i: i["time"], reverse=True)[:LIMIT])


def flags(items: list[dict], now: dt.datetime) -> list[str]:
    """RECENT_RESULTS / RECENT_POLICY when such a headline is within RECENT_DAYS days of `now`."""
    recent = {i["tag"] for i in items if now - i["time"] <= dt.timedelta(days=RECENT_DAYS)}
    return [f"RECENT_{t}" for t in ("RESULTS", "POLICY") if t in recent]


def headlines(client, company: str, symbol: str, now: dt.datetime) -> dict:
    """Fetch and parse; {"items", "flags", "sentiment"} or {"unavailable": reason} (never an empty 'all clear' on failure)."""
    try:
        response = client.get(url(company, symbol), timeout=15, stream=True)
        try:
            response.raise_for_status()
            data = b""
            for chunk in response.iter_content(65536):   # decompressed bytes: a gzip bomb hits the cap too
                data += chunk
                if len(data) > MAX_BYTES:
                    raise ValueError("response larger than MAX_BYTES")
        finally:
            response.close()
        items = parse(data, now)   # bytes: the XML declaration decides the encoding
    except Exception as exc:  # a news outage must not break the page; it is shown as unavailable
        return {"unavailable": type(exc).__name__}
    return {"items": items, "flags": flags(items, now), "sentiment": summarise(items, now)}
