"""Company news that matters, in the exchange's own words of what kind it is: NSE's announcements -> `exchange_daily_facts`, kind 'notice', one row an announcement (used by `exchange_extras`).

Of about 350 announcements a day only the kinds in KINDS are kept (about 30): an auditor or the chief executive leaves, a rating changes, a payment is missed, a regulator or court rules, a big order is won.
A description, never a signal: whether an order or a rating is good news is not judged here. The weight only says how loud the app should be: 2 = reason to look twice for a month, 1 = for a week, 0 = shown only.
Failure model (written before the code):
- NSE names the kind; a new or changed name is not guessed: it is left out, and an answer that holds none of the known kinds is refused as broken.
- The same announcement comes in every run of a week: its own number is the key, so it is stored once.
- "Suspension of trading" is mostly about matured bonds, and most resignations are not of the people who run the company: both are kept only when the text says so.
- The loud kinds can name persons (who resigned, who was arrested): their text is not kept, only the kind and the filing's address.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any

import exchange_daily as ed
import exchange_probe as ep

LOOK, WEEK, SHOWN = 2, 1, 0
LEAVES = re.compile(r"chief executive|managing director|chief financial|\bceo\b|\bcfo\b", re.IGNORECASE)
SHARES = re.compile(r"equity share", re.IGNORECASE)
RULED = (SHOWN, "a regulator, court or tax office ruled", None)
ASKED = (WEEK, "the exchange asked about its price or volume", None)
WORK = (LOOK, "work stopped at a plant or site", None)
LEFT = (LOOK, "the chief executive, managing director or finance chief leaves", LEAVES)
AUDIT = (LOOK, "forensic audit", None)
RATED = (SHOWN, "credit rating given or confirmed", None)
ENDS = (LOOK, "the shares may leave the exchange", None)
# NSE's kind, lower case and single-spaced -> (weight, what the app says, words its text must hold)
KINDS: dict[str, tuple[int, str, re.Pattern[str] | None]] = {
    "resignation of statutory auditor": (LOOK, "the auditor resigned", None), "change in auditors": (SHOWN, "auditor changed", None),
    "initiation of forensic audit": AUDIT, "final forensic audit report": AUDIT,
    "defaults on payment of interest/principal": (LOOK, "missed a payment to lenders", None), "fraud/default/arrest": (LOOK, "fraud, default or arrest reported", None),
    "corporate insolvency resolution process": (LOOK, "insolvency proceedings in the news", None),
    "reasons for delayed/non-submission of financial results": (LOOK, "results are late", None),
    "suspension of trading": (LOOK, "trading in the shares will stop", SHARES), "delisting": ENDS, "voluntary delisting": ENDS,
    "resignation": LEFT, "resignation of director/kmp/smp": LEFT, "cessation": LEFT,
    "credit rating- revision": (LOOK, "credit rating changed (up or down: read it)", None), "credit rating": RATED, "credit rating- new": RATED, "credit rating- others": RATED,
    "disruption of operations": WORK, "strikes/lockouts/disturbances": WORK, "closure of operations": WORK,
    "spurt in volume": ASKED, "price movement": ASKED, "rumour verification - regulation 30(11)": ASKED,
    "bagging/receiving of orders/contracts": (SHOWN, "won an order", None),
    "action(s) taken or orders passed": RULED, "action(s) initiated or orders passed": RULED,
    "pendency of litigation(s)/dispute(s) or the outcome impacting the company": (SHOWN, "a court case", None),
    "delay/default in the payment of fines/penalties/dues etc. to authority": (SHOWN, "a fine or dues paid late", None),
    "qualified institutional placement": (SHOWN, "sells new shares to institutions", None), "rights issue": (SHOWN, "offers new shares to its holders", None),
    "capacity addition": (SHOWN, "adds capacity", None), "commencement of commercial production/operations": (SHOWN, "a new plant or site starts", None),
}
SAID = re.compile(r"^.{0,120}?\bhas informed the exchange\s*(?:about|regarding|that)?\s*", re.IGNORECASE)          # the opening every filing shares
TEXT, PERIOD, MIN_RECORDS, MAX_DAYS = 200, 7, 300, 60
SOURCE = "nse-api/corporate-announcements"


def parse(raw: bytes, first: date, last: date, *, observed_at: datetime) -> list[dict[str, Any]]:
    """The kept announcements of `first`..`last`: value = weight, detail = what, the exchange's name of the kind, the company's own words where they add something, and the filing's address. A short answer, or one without any known kind, is refused."""
    from exchange_extras import _records
    records = _records(raw, "announcements answer")
    rows = {}
    for r in records:
        kind = " ".join(str(r.get("desc") or "").split()).casefold()
        symbol, number, words = str(r.get("symbol") or ""), str(r.get("seq_id") or ""), " ".join(str(r.get("attchmntText") or "").split())
        if kind not in KINDS or not ed.SYMBOL.fullmatch(symbol) or not number:
            continue
        weight, what, needs = KINDS[kind]
        if needs is not None and not needs.search(words):
            continue
        try:
            at = datetime.strptime(str(r.get("an_dt")), "%d-%b-%Y %H:%M:%S")
        except ValueError:
            continue
        said = SAID.sub("", words)
        detail = {"what": what, "kind": " ".join(str(r["desc"]).split()), "at": f"{at:%H:%M}"}
        if (weight == SHOWN or "rating" in kind) and said and " ".join(said.casefold().split()) != kind and "regulation 30" not in said.casefold():          # the loud kinds can name persons
            detail["said"] = said[:TEXT]
        if ep.nse_url(r.get("attchmntFile")):
            detail["file"] = r["attchmntFile"]
        rows[number] = ed.row("notice", at.date(), symbol, key=number, value=weight, detail=detail, source=SOURCE, observed_at=observed_at)
    if len(records) < MIN_RECORDS or not rows:
        raise ed.FactError(f"announcements answer: {len(records)} records, {len(rows)} of a known kind, for {first} to {last}")
    return list(rows.values())


def plan(today: date, days: int, *, observed_at: datetime) -> list[tuple[str, str, Callable[[bytes], list[dict[str, Any]]]]]:
    """(name, address, parser) for at least the last `days` days, in whole weeks so that no answer grows too long."""
    from exchange_extras import API
    out = []
    for back in range(0, days, PERIOD):
        last = today - timedelta(days=back)
        first = last - timedelta(days=PERIOD - 1)          # always a whole week: a lone Sunday would look like a broken answer
        out.append(("notices", f"{API}corporate-announcements?index=equities&from_date={first:%d-%m-%Y}&to_date={last:%d-%m-%Y}", lambda raw, a=first, b=last: parse(raw, a, b, observed_at=observed_at)))
    return out
