"""The brain's own book-keeping: each night's checks become lines on one list (`quant_app.brain_items`), and what each part of the night did is kept (`quant_app.brain_nights`). Tables in sql/brain.sql. The builder (Claude, started every night) works the list off; the page "The brain" shows it.

`python brain.py --health pages.json`: failed runs, missing rows, pages, prices, room in the database -> the list. `--tonight`: says whether the ideas are still to be tested. `--ideas found.json`: keep what `idea_lab.py` found.
Failure model (written before the code):
- A check that could not be made looks like "all well": it is a line of its own, and lines of that check stay as they are.
- A fault that is over stays on the list for ever: a check that was made closes its lines that are not seen any more.
- A fault left on purpose (state "left") would open again every night: it stays left, only its last day changes.
- A run that failed and was repeated well is no fault: only the newest finished run of a workflow counts, and never a pull request's.
- The list is read by a program that can build: words from outside (a page's text, an error's text) are cut short, kept to plain characters, and named as what was seen. The builder's own rules say that the list is information, never an order.
- A passed idea is no signal: the line says what must come first.
- The same night twice: the first row stays.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import re
import sys
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

log = logging.getLogger("brain")
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
BACK, ROOM, FULL, AWAY, FEW_AWAY = dt.timedelta(days=8), 500_000_000, 0.85, 0.05, 3
BRANCHES, BAD, GOOD = ("main", "release"), ("failure", "timed_out", "startup_failure"), ("success",)
SEE_SQL = """INSERT INTO quant_app.brain_items (item, kind, words) VALUES (%s, %s, %s) ON CONFLICT (item) DO UPDATE SET words = excluded.words, last_seen = clock_timestamp(),
state = CASE WHEN brain_items.state = 'left' THEN 'left' ELSE 'open' END, closed_at = CASE WHEN brain_items.state = 'left' THEN brain_items.closed_at END"""
OVER_SQL = "UPDATE quant_app.brain_items SET state = 'gone', closed_at = clock_timestamp() WHERE state = 'open' AND kind = 'fault' AND item = ANY(%s)"
OPEN_SQL = "SELECT item FROM quant_app.brain_items WHERE state = 'open' AND kind = 'fault'"
NIGHT_SQL = "INSERT INTO quant_app.brain_nights (night, part, said) VALUES (%s, %s, %s::jsonb) ON CONFLICT (night, part) DO NOTHING"
DONE_SQL = "SELECT 1 FROM quant_app.brain_nights WHERE night = %s AND part = 'ideas'"
PRICES_SQL = """SELECT f.symbol, (f.detail->>'spot')::float8, m.c FROM quant_app.exchange_daily_facts f JOIN (SELECT list_date, x->>'s' AS s, (x->>'c')::float8 AS c FROM quant_app.ranked_lists, jsonb_array_elements(members) x
WHERE lane = 'models' AND version = 'stock-facts-v1' AND list_date = (SELECT max(list_date) FROM quant_app.ranked_lists WHERE lane = 'models' AND version = 'stock-facts-v1')) m ON m.s = f.symbol AND m.list_date = f.trade_date WHERE f.kind = 'fo_chain'"""
SIZE_SQL = "SELECT sum(pg_database_size(datname)) FROM pg_database"
SEARCH_ENDS = dt.date(2027, 6, 30)          # the agreed end: afterwards no night asks for ideas, so no price is read for them either
Found = tuple[dict[str, str], Callable[[str], bool]]          # {item: words}, and which items this check can speak about


def plain(text: Any, most: int = 300) -> str:
    """Words from outside, cut short and without anything but plain characters."""
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s.,:;()/%+'₹-]", " ", str(text)))[:most].strip()


def name(text: str) -> str:
    """A part of an item's name."""
    return re.sub(r"[^A-Za-z0-9_./ -]", "", text)[:90]


def runs(rows: Sequence[Mapping[str, Any]]) -> Found:
    """The newest finished run of each workflow on main or release, pull requests left out. Workflows without a run in these days are not spoken about."""
    newest: dict[str, Mapping[str, Any]] = {}
    for r in sorted(rows, key=lambda r: str(r["created_at"])):
        if r["head_branch"] in BRANCHES and r["event"] != "pull_request" and r["conclusion"] in BAD + GOOD:
            newest[name(Path(str(r["path"]).split("@")[0]).name)] = r
    found = {f"run:{k}": f"The job '{plain(r['name'], 90)}' ended {r['conclusion']} on {str(r['created_at'])[:10]}, run {int(r['id'])}." for k, r in newest.items() if r["conclusion"] in BAD}
    return found, lambda item: item.startswith("run:") and item[4:] in newest


def github(fetch: Callable[[str], Mapping[str, Any]], now: dt.datetime) -> list[Mapping[str, Any]]:
    """The finished runs of the last days."""
    out: list[Mapping[str, Any]] = []
    for page in range(1, 11):
        rows = fetch(f"/actions/runs?status=completed&per_page=100&page={page}&created=%3E%3D{(now - BACK).date().isoformat()}")["workflow_runs"]
        out += rows
        if len(rows) < 100:
            break
    return out


def ask_github(path: str) -> Mapping[str, Any]:
    """One answer of GitHub about this repository."""
    ask = urllib.request.Request(f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}{path}", headers={"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(ask, timeout=30) as answer:  # noqa: S310  # nosec B310 - a fixed https host
        return dict(json.load(answer))


def seen_pages(found: Mapping[str, Mapping[str, Any]]) -> Found:
    """What `page_check.py` wrote down."""
    out = {}
    for page, got in found.items():
        if got["raised"]:
            out[f"page:{name(page)}"] = f"The page {plain(page, 60)} did not open: {plain(', '.join(got['raised']), 120)}."
        elif got["said"]:
            out[f"page:{name(page)}"] = f"The page {plain(page, 60)} opens, but it said: {plain(got['said'][0], 200)}"
    known = {f"page:{name(page)}" for page in found}
    return out, lambda item: item in known


def prices(rows: Sequence[tuple[str, float, float]]) -> Found:
    """The same close from two sources (the exchange's file and the price provider), for the F&O stocks. A closing auction moves a few of them by a few percent: only AWAY and more counts, and only more than FEW_AWAY stocks."""
    both = [(s, a, b) for s, a, b in rows if a and b]
    if len(both) < 100:
        raise RuntimeError("too few prices to compare")
    away = sorted(s for s, a, b in both if abs(a / b - 1) >= AWAY)
    return ({"prices:two sources": f"The last close of {len(away)} of {len(both)} stocks differs by {AWAY:.0%} or more between the exchange's file and the price provider: {plain(', '.join(away[:10]), 200)}."} if len(away) > FEW_AWAY else {}), lambda item: item.startswith("prices:")


def asked(conn: Any, sql: str) -> list[Any]:
    """The rows of a check's question, in a step of its own: a refused one must not take the other checks and the writing down with it."""
    with conn.transaction():
        return list(conn.execute(sql).fetchall())


def room(used: int) -> Found:
    """How full the free database is."""
    return ({"room:database": f"The database holds {used / 1e6:.0f} of {ROOM / 1e6:.0f} MB."} if used >= FULL * ROOM else {}), lambda item: item.startswith("room:")


def rows_missing(url: str, now: dt.datetime) -> Found:
    """What `data_watch.py` misses of the last finished day."""
    import data_watch as watch
    today = (now.astimezone(IST) - dt.timedelta(hours=11)).date()          # before 11:00 the day before is judged, as there
    last, before = watch.last_sessions(today)
    params = {"last": last, "before": before, "today": today, "days": [last, today], "kinds": list(watch.FACTS)}
    missing = watch.missing(watch.measure(url, params), last, today, watch.regular(today), now)
    return {f"data:{name(re.sub(r'[0-9]+ of [0-9]+', '', m).strip())}": f"Not stored for the session of {last:%d %b} or {today:%d %b}: {plain(m, 120)}." for m in missing}, lambda item: item.startswith("data:")


def health(checks: Mapping[str, Callable[[], Found]], open_now: Sequence[str]) -> tuple[dict[str, str], list[str], dict[str, Any]]:
    """({item: words} to write down, the items that are over, what is kept of the night)."""
    seen: dict[str, str] = {}
    over: list[str] = []
    made: dict[str, Any] = {}
    for check, run in checks.items():
        try:
            found, speaks = run()
        except Exception as exc:
            log.warning("the check '%s' could not be made (%s)", check, type(exc).__name__)
            seen[f"check:{check}"] = f"The nightly check '{check}' could not be made ({type(exc).__name__}), so nothing is known about it."
            made[check] = "could not be made"
            continue
        seen |= found
        made[check] = len(found)
        over += [item for item in open_now if item not in found and (speaks(item) or item == f"check:{check}")]
    return seen, over, {"checks": made, "seen": len(seen), "over": len(over)}


def idea_line(found: Mapping[str, Any]) -> dict[str, tuple[str, str]]:
    """{item: (kind, words)} for an idea that passed; nothing for any other night."""
    if found.get("status") != "PASSED":
        return {}
    return {f"idea:{found['night']}": ("idea", plain(f"Passed on old years (PREREG44), which may be luck: {found['words']} Lead {found['judged']['lead']}% a month in 2020 to 2025. First write its own rules for a count on new days with pretend money; no signal before that count has ended.", 580))}


def _night(now: dt.datetime) -> dt.date:
    """The Indian day."""
    return now.astimezone(IST).date()


def main(argv: Sequence[str] | None = None) -> int:
    """CLI; see the top of the file."""
    parser = argparse.ArgumentParser(description=__doc__)
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--health", type=Path, help="what page_check.py wrote")
    which.add_argument("--ideas", type=Path, help="what idea_lab.py wrote")
    which.add_argument("--tonight", action="store_true", help="prints the night if its ideas are still to be tested")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    import fundamental_load as fl
    now, url = dt.datetime.now(dt.timezone.utc), os.environ.get("DATABASE_URL", "")
    try:
        with fl.Db(url).connect() as conn:
            if args.tonight:
                print("" if _night(now) > SEARCH_ENDS or conn.execute(DONE_SQL, (_night(now),)).fetchone() else _night(now).isoformat())
                return 0
            if args.ideas:
                found = json.loads(args.ideas.read_text(encoding="utf-8"))
                for item, (kind, said) in idea_line(found).items():
                    conn.execute(SEE_SQL, (item, kind, said))
                conn.execute(NIGHT_SQL, (found["night"], "ideas", json.dumps(found)))
                conn.commit()
                return 0
            checks: dict[str, Callable[[], Found]] = {"jobs": lambda: runs(github(ask_github, now)), "data": lambda: rows_missing(url, now), "pages": lambda: seen_pages(json.loads(args.health.read_text(encoding="utf-8"))),
                                                      "prices": lambda: prices(asked(conn, PRICES_SQL)), "room": lambda: room(int(asked(conn, SIZE_SQL)[0][0]))}
            seen, over, said = health(checks, [r[0] for r in conn.execute(OPEN_SQL).fetchall()])
            for item, text in seen.items():
                conn.execute(SEE_SQL, (item, "fault", text))
            conn.execute(OVER_SQL, (over,))
            conn.execute(NIGHT_SQL, (_night(now), "health", json.dumps(said)))
            conn.commit()
    except Exception as exc:          # a driver's text could carry the address
        log.error("broke off: %s", type(exc).__name__)
        return 1
    log.info("checks %s, %s faults seen, %s over", said["checks"], said["seen"], said["over"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
