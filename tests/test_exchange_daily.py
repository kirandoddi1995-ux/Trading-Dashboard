"""exchange_daily: strict parsers for NSE's free daily files, change detection and the run loop (fake NSE, fake database, invented numbers)."""
import json
from datetime import date, datetime, timezone

import pytest

import exchange_daily as ed

DAY = date(2026, 12, 18)
NOW = datetime(2026, 12, 18, 14, 0, tzinfo=timezone.utc)
HEAD = "SYMBOL, SERIES, DATE1, PREV_CLOSE, OPEN_PRICE, HIGH_PRICE, LOW_PRICE, LAST_PRICE, CLOSE_PRICE, AVG_PRICE, TTL_TRD_QNTY, TURNOVER_LACS, NO_OF_TRADES, DELIV_QTY, DELIV_PER\n"


def line(symbol, *, series="EQ", day="18-Dec-2026", traded="1000", deliv="400", pct="40.00"):
    """One bhavcopy line with invented prices."""
    return f"{symbol}, {series}, {day}, 10, 10, 11, 9, 10, 10, 10, {traded}, 1.0, 5, {deliv}, {pct}\n"


def raw(*lines, head=HEAD):
    """A file as bytes."""
    return (head + "".join(lines)).encode()


UNIVERSE = [f"S{i}" for i in range(10)]


def test_delivery_parses_universe_eq_rows_and_skips_dashes_other_series_and_outsiders():
    """Only EQ rows of universe stocks with a reported delivery are kept; a dash is 'not reported', never zero."""
    data = raw(*(line(s, deliv=str(100 + i), pct=f"{10 + i}.50") for i, s in enumerate(UNIVERSE)), line("OUT"), line("BEX", series="BE", deliv="-", pct="-"),
               line("S0", series="BE"), line("S1X", deliv="-", pct="-"))
    rows = ed.parse_delivery(data, DAY, UNIVERSE, observed_at=NOW)
    assert [r["symbol"] for r in rows] == UNIVERSE and rows[3]["value"] == 13.5 and rows[3]["qty"] == 103.0
    assert {r["kind"] for r in rows} == {"delivery"} and rows[0]["trade_date"] == DAY and rows[0]["key"] == "" and rows[0]["source"] == ed.SOURCE_DELIVERY


def test_a_file_cut_inside_a_quoted_cell_is_refused():
    """The last cell lost its closing quote: 4 would pass for 40. A complete quoted cell is fine."""
    whole = b'A,B\n1,2\n3,"40"\n'
    assert ed._table(whole, ("A", "B"), "file") == [{"A": "1", "B": "2"}, {"A": "3", "B": "40"}]
    with pytest.raises(ed.FactError, match="file"):
        ed._table(whole[:-3], ("A", "B"), "file")


def test_delivery_without_a_universe_keeps_every_eq_row():
    """No universe: all reported EQ rows (used for a dry look at a file)."""
    assert [r["symbol"] for r in ed.parse_delivery(raw(line("A"), line("B"), line("C", series="GS")), DAY, None, observed_at=NOW)] == ["A", "B"]


@pytest.mark.parametrize("bad, why", [
    (raw(line("S0", day="17-Dec-2026"), *(line(s) for s in UNIVERSE[1:])), "dated"),
    (raw(line("S0", traded="100", deliv="101", pct="40"), *(line(s) for s in UNIVERSE[1:])), "above traded"),
    (raw(line("S0", pct="100.5"), *(line(s) for s in UNIVERSE[1:])), "above 100%"),
    (raw(line("S0", pct="-1"), *(line(s) for s in UNIVERSE[1:])), "impossible"),
    (raw(line("S0", pct="abc"), *(line(s) for s in UNIVERSE[1:])), "unreadable figure"),
    (raw(line("S0", day="18/12/2026"), *(line(s) for s in UNIVERSE[1:])), "unreadable date"),
    (raw(line("S0"), line("S0"), *(line(s) for s in UNIVERSE[1:])), "twice"),
    (raw(*(line(s) for s in UNIVERSE[:7])), "covers 7 of 10"),
    (raw(), "covers 0 of 10"),
    (raw(line("S0"), head=HEAD.replace("DELIV_PER", "DELIV_PCT")), "header changed"),
    (b"", "empty file"),
    (b"\xff\xfe\x00", "not UTF-8")])
def test_delivery_refuses_a_file_that_cannot_be_right(bad, why):
    """Wrong day, impossible figures, duplicates, a partial file, a changed header or an empty file stop the run instead of storing a guess."""
    with pytest.raises(ed.FactError, match=why):
        ed.parse_delivery(bad, DAY, UNIVERSE, observed_at=NOW)


def test_delivery_row_dates_are_case_insensitive():
    """NSE prints months as 'Dec' in this file; 'DEC' is read the same."""
    rows = ed.parse_delivery(raw(*(line(s, day="18-DEC-2026") for s in UNIVERSE)), DAY, UNIVERSE, observed_at=NOW)
    assert len(rows) == 10


def ban_file(day, *symbols, title=None):
    """A ban file in NSE's layout: a title naming the trade date, then numbered symbol lines."""
    head = title if title is not None else f"Securities in Ban For Trade Date {day:%d-%b-%Y}:".upper()
    return (head + "\n" + "".join(f"{i},{s}\n" for i, s in enumerate(symbols, 1))).encode()


def test_ban_rows_include_a_file_row_so_an_empty_day_is_still_recorded():
    """Banned symbols become fo_ban rows; the sentinel fo_ban_file row (symbol '*') carries their count and the file's hash."""
    rows = ed.ban_rows(ban_file(DAY, "IDEA", "RBLBANK"), DAY, observed_at=NOW)
    assert [(r["kind"], r["symbol"]) for r in rows] == [("fo_ban_file", "*"), ("fo_ban", "IDEA"), ("fo_ban", "RBLBANK")]
    import hashlib
    assert rows[0]["value"] == 2.0 and json.loads(rows[0]["detail"])["sha256"] == hashlib.sha256(ban_file(DAY, "IDEA", "RBLBANK")).hexdigest()
    empty = ed.ban_rows(ban_file(DAY), DAY, observed_at=NOW)
    assert [(r["kind"], r["value"]) for r in empty] == [("fo_ban_file", 0.0)]


@pytest.mark.parametrize("bad", [b"", b"SYMBOL\nIDEA\n", ban_file(DAY, "IDEA").replace(b"18-DEC", b"19-DEC"), b"Securities in Ban For Trade Date 18-DEC-2026:\nIDEA\n",
                                 b"Securities in Ban For Trade Date 18-DEC-2026:\n2,IDEA\n", b"Securities in Ban For Trade Date 18-DEC-2026:\n1,id ea\n",
                                 b"Securities in Ban For Trade Date 18-DEC-2026:\n1,IDEA\n2,IDEA\n", b"Securities in Ban For Trade Date 18-DEC-2026:\n1,IDEA,x\n",
                                 b"Securities in Ban For Trade Date 18-DEC-2026:\n1,IDEA\n3,RBLBANK\n", b"\xff\xfe",
                                 b"Securities in Ban For Trade Date 18-DEC-2026:\nNo Securities in Ban Period\n1,IDEA\n", b"Securities in Ban For Trade Date 18-DEC-2026:\n1,IDEA\nNo Securities in Ban Period\n",
                                 b"Securities in Ban For Trade Date 18-DEC-2026:\nNo Securities in Ban Period\nNo Securities in Ban Period\n"])
def test_ban_rows_refuse_a_bad_file(bad):
    """An empty file, an old-style header, a wrong date, a missing or skipped number, a malformed or repeated symbol or an extra cell is a FactError."""
    with pytest.raises(ed.FactError, match="ban file"):
        ed.ban_rows(bad, DAY, observed_at=NOW)


def test_ban_title_accepts_case_and_colon_variants_and_a_no_securities_line():
    """The title is matched ignoring case and the trailing colon; an empty list may carry a 'no securities' line."""
    assert ed.parse_ban(b"securities in ban for trade date 18-dec-2026\n1,IDEA\n", DAY) == ["IDEA"]
    assert ed.parse_ban(b"Securities in Ban For Trade Date 18-DEC-2026:\nNo Securities in Ban Period\n", DAY) == []
    assert ed.parse_ban(b"\n\nSecurities in Ban For Trade Date 18-DEC-2026:\n\n1, IDEA \n\n", DAY) == ["IDEA"]
    assert ed.ban_url(DAY) == "https://nsearchives.nseindia.com/archives/fo/sec_ban/fo_secban_18122026.csv"


DEAL_HEAD = "Date,Symbol,Security Name,Client Name,Buy/Sell,Quantity Traded,Trade Price / Wght. Avg. Price,Remarks\n"


def test_deals_parse_with_stable_keys_and_normalised_client_names():
    """Each deal carries a content-hash key, so the same deal read twice is one row; client spacing and case do not change the key."""
    a = ("18-DEC-2026,ABC,Abc Ltd,Fund  One,BUY,\"1,00,000\",250.50,-\n18-DEC-2026,ABC,Abc Ltd,Fund Two,SELL,5000,251.00,-\n"
         "18-DEC-2026,XYZ&CO,Xyz,Fund One,buy,10,99.9,-\n")
    rows = ed.parse_deals((DEAL_HEAD + a).encode(), "bulk_deal", observed_at=NOW)
    assert [r["symbol"] for r in rows] == ["ABC", "ABC", "XYZ&CO"] and rows[0]["qty"] == 100000.0 and rows[0]["value"] == 250.5
    assert json.loads(rows[0]["detail"]) == {"client": "FUND ONE", "side": "BUY", "name": "Abc Ltd"} and rows[0]["trade_date"] == DAY
    again = ed.parse_deals((DEAL_HEAD + a.replace("Fund  One", "FUND ONE")).encode(), "bulk_deal", observed_at=NOW)
    assert [r["key"] for r in again] == [r["key"] for r in rows] and len({r["key"] for r in rows}) == 3
    assert {r["source"] for r in rows} == {ed.SOURCE_BULK} and ed.parse_deals((DEAL_HEAD + a).encode(), "block_deal", observed_at=NOW)[0]["source"] == ed.SOURCE_BLOCK


def test_deals_header_only_or_a_no_records_line_is_no_deals():
    """No deals today is a normal day, not an error."""
    assert ed.parse_deals(DEAL_HEAD.encode(), "bulk_deal", observed_at=NOW) == []
    assert ed.parse_deals((DEAL_HEAD + "No Records,,,,,,,\n").encode(), "block_deal", observed_at=NOW) == []


@pytest.mark.parametrize("body, why", [
    ("18-DEC-2026,ABC,A,C,HOLD,10,5,-\n", "side"), ("18-DEC-2026,ABC,A,C,BUY,0,5,-\n", "without quantity"),
    ("18-DEC-2026,ABC,A,C,BUY,10,0,-\n", "without quantity"), ("18-DEC-2026,ABC,A,C,BUY,-5,5,-\n", "impossible"),
    ("18-DEC-2026,ABC,A,C,BUY,ten,5,-\n", "unreadable figure"), ("2026-12-18,ABC,A,C,BUY,10,5,-\n", "unreadable date")])
def test_deals_refuse_impossible_rows(body, why):
    """An unknown side, a zero or negative or unreadable figure, or an unreadable date raises."""
    with pytest.raises(ed.FactError, match=why):
        ed.parse_deals((DEAL_HEAD + body).encode(), "bulk_deal", observed_at=NOW)


def test_deals_refuse_a_changed_header_and_an_unknown_kind():
    """A renamed column and a kind that is not a deal both raise."""
    with pytest.raises(ed.FactError, match="header changed"):
        ed.parse_deals(DEAL_HEAD.replace("Client Name", "Who").encode(), "bulk_deal", observed_at=NOW)
    with pytest.raises(ed.FactError, match="not a deal"):
        ed.parse_deals(DEAL_HEAD.encode(), "delivery", observed_at=NOW)


def test_membership_first_run_writes_a_base_then_only_changes():
    """No stored set: every member once with key 'base'. Later: adds and drops only; an unchanged list writes nothing."""
    first = ed.membership_rows(None, ["B", "A"], DAY, observed_at=NOW)
    assert [(r["kind"], r["symbol"], r["key"]) for r in first] == [("index_add", "A", "base"), ("index_add", "B", "base")]
    later = ed.membership_rows({"A", "B"}, ["B", "C"], DAY, observed_at=NOW)
    assert [(r["kind"], r["symbol"], r["key"]) for r in later] == [("index_add", "C", ed.event_key(NOW)), ("index_drop", "A", ed.event_key(NOW))]
    assert ed.event_key(NOW) == "20261218T140000000000" and ed.event_key(NOW) != ed.event_key(NOW.replace(microsecond=1))
    assert ed.membership_rows({"A"}, ["A"], DAY, observed_at=NOW) == []
    with pytest.raises(ed.FactError, match="empty"):
        ed.membership_rows({"A"}, [], DAY, observed_at=NOW)


def test_stored_members_replays_events_and_handles_re_entry():
    """The latest event per symbol decides; a stock dropped and later re-added is a member; nothing stored is None."""
    d1, d2, d3 = date(2026, 1, 1), date(2026, 6, 1), date(2026, 12, 1)
    t = datetime(2026, 1, 1, tzinfo=timezone.utc)
    events = [("index_add", "A", d1, t), ("index_add", "B", d1, t), ("index_drop", "A", d2, t), ("index_add", "A", d3, t), ("index_drop", "B", d2, t)]
    assert ed.stored_members(events) == {"A"}
    assert ed.stored_members([("index_add", "X", d1, t), ("index_drop", "X", d1, t.replace(hour=1))]) == set()          # same day: the later observation wins
    assert ed.stored_members([("index_drop", "X", d1, t), ("index_add", "X", d1, t.replace(hour=1))]) == {"X"}         # dropped then re-added the same day
    assert ed.stored_members([("index_add", "X", d1, t.replace(hour=1)), ("index_drop", "X", d1, t)]) == {"X"}         # arrival order does not matter
    assert ed.stored_members([]) is None


def test_row_validates_kind_symbol_and_numbers():
    """Unknown kinds, bad symbols and non-finite figures cannot become rows; '*' is allowed for file-level rows."""
    for kw in ({"kind": "nope", "symbol": "A"}, {"kind": "delivery", "symbol": "a b"}, {"kind": "delivery", "symbol": "A", "value": float("nan")},
               {"kind": "delivery", "symbol": "A", "qty": float("inf")}):
        with pytest.raises(ed.FactError):
            ed.row(day=DAY, source="s", observed_at=NOW, **kw)
    assert ed.row("fo_ban_file", DAY, "*", source="s", observed_at=NOW)["symbol"] == "*"
    assert ed.row("delivery", DAY, "M&M", source="s", observed_at=NOW, detail={"b": 1, "a": 2})["detail"] == '{"a":2,"b":1}'


def test_weekdays_back_skips_weekends_and_is_oldest_first():
    """Friday 18 Dec 2026 and 3 weekdays back: Wed, Thu, Fri; over a weekend it walks past it."""
    assert ed.weekdays_back(date(2026, 12, 18), 3) == [date(2026, 12, 16), date(2026, 12, 17), date(2026, 12, 18)]
    assert ed.weekdays_back(date(2026, 12, 20), 2) == [date(2026, 12, 17), date(2026, 12, 18)]         # a Sunday
    assert ed.weekdays_back(date(2026, 12, 21), 3) == [date(2026, 12, 17), date(2026, 12, 18), date(2026, 12, 21)]


NIFTY_HEAD = "Company Name,Industry,Symbol,Series,ISIN Code\n"


def nifty(symbols):
    """A NIFTY 500 file with enough members to pass the parser's size check."""
    return (NIFTY_HEAD + "".join(f"Co {s},Industry,{s},EQ,INE{i:06d}01{i % 10}\n" for i, s in enumerate(symbols))).encode()


class FakeDb:
    """Records inserted rows and serves stored index events."""

    def __init__(self, events=()):
        self.events, self.rows, self.inserts = list(events), [], 0

    def connect(self):
        """Context manager like the real repository."""
        outer = self

        class Conn:
            def __enter__(self_inner):
                return self_inner

            def __exit__(self_inner, *a):
                return False

            def cursor(self_inner):
                return Cur()

            def commit(self_inner):
                pass

        class Cur:
            rowcount = 1

            def __enter__(self_cur):
                return self_cur

            def __exit__(self_cur, *a):
                return False

            def execute(self_cur, sql, params=None):
                """Record the rows of one insert whose key is not stored yet, and report how many there were."""
                if params is not None:
                    outer.inserts += 1
                    held = {(r["kind"], r["trade_date"], r["symbol"], r["key"]) for r in outer.rows}
                    rows = [{**r, "trade_date": date.fromisoformat(r["trade_date"]), "observed_at": datetime.fromisoformat(r["observed_at"])} for r in json.loads(params[0])]
                    new = [r for r in rows if (r["kind"], r["trade_date"], r["symbol"], r["key"]) not in held]
                    outer.rows += new
                    self_cur.rowcount = len(new)
                self_cur.last = sql

            def fetchall(self_cur):
                return outer.events

        return Conn()


MEMBERS = [f"S{i}" for i in range(500)]


PART_HEAD = ("Client Type,Future Index Long,Future Index Short,Future Stock Long,Future Stock Short,Option Index Call Long,Option Index Put Long,"
             "Option Index Call Short,Option Index Put Short,Option Stock Call Long,Option Stock Put Long,Option Stock Call Short,Option Stock Put Short,"
             "Total Long Contracts,Total Short Contracts")
PART_NAMES = [h.upper().replace(" ", "") for h in PART_HEAD.split(",")][1:13]


def participant_figures():
    """Invented, balanced contracts: each participant's shorts are the next one's longs, so total long equals total short."""
    longs = [[(k + 1) * 10 * (j + 1) for j in range(6)] for k in range(4)]
    out = []
    for k in range(4):
        shorts = longs[(k + 1) % 4]
        d = {}
        for j, name in enumerate(("FUTUREINDEXLONG", "FUTURESTOCKLONG", "OPTIONINDEXCALLLONG", "OPTIONINDEXPUTLONG", "OPTIONSTOCKCALLLONG", "OPTIONSTOCKPUTLONG")):
            d[name], d[name.replace("LONG", "SHORT")] = longs[k][j], shorts[j]
        out.append(d)
    return out


def participant_file(day, *, title=None, edit=None, drop=None):
    """A participant OI file as bytes; `edit(rows)` changes the row dicts (who -> columns) before it is written."""
    rows = {w: d for w, d in zip(("Client", "DII", "FII", "Pro"), participant_figures())}
    for d in rows.values():
        d["TOTALLONGCONTRACTS"] = sum(v for k, v in d.items() if k.endswith("LONG"))
        d["TOTALSHORTCONTRACTS"] = sum(v for k, v in d.items() if k.endswith("SHORT"))
    rows["TOTAL"] = {k: sum(rows[w][k] for w in ("Client", "DII", "FII", "Pro")) for k in rows["Client"]}
    if edit:
        edit(rows)
    lines = [title or f"Participant wise Open Interest (no. of contracts) in Equity Derivatives as on {day:%b} {day.day}, {day.year}", PART_HEAD]
    for who, d in rows.items():
        if who != drop:
            lines.append(",".join([who] + [str(d[n]) for n in PART_NAMES + ["TOTALLONGCONTRACTS", "TOTALSHORTCONTRACTS"]]))
    return ("\n".join(lines) + "\n").encode()


def files(day, *, ban="default", deals=True):
    """A fake NSE: url -> (status, body) for one day."""
    ban = ban_file(day, "IDEA") if ban == "default" else ban
    delivery = raw(*(line(s, day=f"{day:%d-%b-%Y}") for s in MEMBERS))
    table = {ed.delivery_url(day): (200, delivery), ed.ban_url(day): (200, ban) if ban is not None else (404, b""), ed.participant_url(day): (200, participant_file(day)), ed.nse_industry.URL: (200, nifty(MEMBERS))}
    if deals:
        table[ed.BULK_URL] = (200, (DEAL_HEAD + f"{day:%d-%b-%Y},ABC,A,C,BUY,10,5,-\n").encode())
        table[ed.BLOCK_URL] = (200, DEAL_HEAD.encode())
    return lambda url: table.get(url, (404, b""))


def test_collect_reports_a_status_per_file_and_reads_deals_only_when_asked():
    """404 is 'missing' (a holiday), any other non-200 is 'unavailable', and the deals files are skipped for past days."""
    rows, status = ed.collect(DAY, get=files(DAY), universe=MEMBERS, observed_at=NOW)
    assert status == {"delivery": "ok", "ban": "ok", "participant_oi": "ok", "bulk": "ok", "block": "ok"} and {r["kind"] for r in rows} == {"delivery", "fo_ban", "fo_ban_file", "bulk_deal", "participant_oi"}
    rows, status = ed.collect(DAY, get=files(DAY), universe=MEMBERS, observed_at=NOW, deals=False)
    assert set(status) == {"delivery", "ban", "participant_oi"} and not any(r["kind"] == "bulk_deal" for r in rows)
    _, status = ed.collect(DAY, get=lambda url: (404, b""), universe=MEMBERS, observed_at=NOW)
    assert set(status.values()) == {"missing"}
    _, status = ed.collect(DAY, get=lambda url: (None, b""), universe=MEMBERS, observed_at=NOW, deals=False)
    assert set(status.values()) == {"unavailable"}


def test_run_dry_run_writes_nothing_and_counts_only():
    """A dry run offers rows but inserts none and reads no database."""
    out = ed.run([DAY], get=files(DAY), repo=None, universe=MEMBERS, dry_run=True, now=NOW, today=DAY)
    assert out["rows_new"] == 0 and out["rows_offered"] == 500 + 2 + 1 + 500 + 48 and out["per_kind"]["delivery"] == 500 and out["dry_run"] is True
    assert out["missing_days"] == 0 and out["files_unavailable"] == 0 and out["index_changes"] == 0


def test_run_inserts_once_and_a_rerun_adds_nothing():
    """Real run: rows go in; the same run again offers the same rows and none are new (insert-only keys)."""
    db = FakeDb()
    first = ed.run([DAY], get=files(DAY), repo=db, universe=MEMBERS, dry_run=False, now=NOW, today=DAY)
    assert first["rows_new"] == first["rows_offered"] == len(db.rows) and {r["kind"] for r in db.rows} >= {"delivery", "fo_ban", "index_add"}
    assert db.inserts == 2          # one statement for the day, one for the index list: never one per row
    events = [(r["kind"], r["symbol"], r["trade_date"], r["observed_at"]) for r in db.rows if r["kind"].startswith("index_")]
    again = ed.run([DAY], get=files(DAY), repo=FakeDb(events), universe=MEMBERS, dry_run=False, now=NOW, today=DAY)
    assert again["index_changes"] == 0
    db2 = FakeDb(events)
    db2.rows = list(db.rows)
    second = ed.run([DAY], get=files(DAY), repo=db2, universe=MEMBERS, dry_run=False, now=NOW, today=DAY)
    assert second["rows_new"] == 0 and second["rows_offered"] > 0


def test_run_counts_holidays_and_stops_on_a_bad_file():
    """A 404 day is counted as missing; a delivery file that fails its checks raises (after the loop) and writes none of that day's files."""
    holiday = ed.run([DAY], get=lambda url: (404, b""), repo=None, universe=MEMBERS, dry_run=True, now=NOW, today=DAY)
    assert holiday["missing_days"] == 1 and holiday["rows_offered"] == 0 and holiday["files_unavailable"] == 1      # only the index list is 'unavailable'
    bad = files(DAY)
    broken = lambda url: (200, raw(line("S0", pct="900"))) if url == ed.delivery_url(DAY) else bad(url)
    db = FakeDb()
    with pytest.raises(ed.FactError):
        ed.run([DAY], get=broken, repo=db, universe=MEMBERS, dry_run=False, now=NOW, today=DAY)
    assert not [r for r in db.rows if r["kind"] == "delivery"]          # the broken file writes nothing; the day's other files are kept
    short_index = lambda url: (200, b"Company Name,Industry,Symbol,Series,ISIN Code\n") if url == ed.nse_industry.URL else bad(url)
    with pytest.raises(ed.FactError, match="NIFTY 500 list"):
        ed.run([DAY], get=short_index, repo=None, universe=MEMBERS, dry_run=True, now=NOW, today=DAY)


def test_run_records_index_changes_against_the_stored_set():
    """With a stored set the run writes only the joiners and leavers."""
    stored = [("index_add", s, date(2026, 1, 1), NOW) for s in MEMBERS[1:]] + [("index_add", "OLD", date(2026, 1, 1), NOW)]
    db = FakeDb(stored)
    out = ed.run([DAY], get=files(DAY), repo=db, universe=MEMBERS, dry_run=False, now=NOW, today=DAY)
    adds = [r["symbol"] for r in db.rows if r["kind"] == "index_add"]
    drops = [r["symbol"] for r in db.rows if r["kind"] == "index_drop"]
    assert out["index_changes"] == 2 and adds == ["S0"] and drops == ["OLD"]


def test_main_argument_checks(monkeypatch, capsys):
    """--days-back must be 1..MAX_DAYS_BACK and a real run needs DATABASE_URL; both exit 2 before any network use."""
    monkeypatch.delenv("DATABASE_URL", raising=False)

    def reached(*a, **k):
        """Fail the test if main goes past its argument checks."""
        raise AssertionError("argument check skipped")

    monkeypatch.setattr(ed.nse_industry, "members", reached)
    assert ed.main(["--dry-run", "--days-back", "0"]) == 2
    assert ed.main(["--dry-run", "--days-back", str(ed.MAX_DAYS_BACK + 1)]) == 2
    assert ed.main(["--days-back", "1"]) == 2
    capsys.readouterr()


def test_workflow_is_weekday_read_only_with_preflight_before_any_write():
    """Weekdays after NSE posts the file; contents read only; a dry run reads no secret; the real load comes after the storage admission; inputs never go straight into a shell line."""
    import pathlib
    text = (pathlib.Path(__file__).resolve().parents[1] / ".github" / "workflows" / "exchange-daily.yml").read_text(encoding="utf-8")
    crons = [ln.split("cron:")[1].strip().strip("'") for ln in text.splitlines() if ln.strip().startswith("- cron:")]
    assert crons == ["43 13 * * 1-5", "47 15 * * 1-5"] and "permissions:\n  contents: read" in text
    assert all(c.split()[0] not in ("0", "30") for c in crons)      # busy minutes are the ones GitHub delays or drops
    assert "permissions:\n  contents: read" in text
    assert "default: true" in text and "type: boolean" in text
    dry = text.split("- name: Dry run")[1].split("- name: Load")[0]
    assert "DATABASE_URL" not in dry and "--dry-run" in dry
    load = text.split("- name: Load")[1]
    assert "--dry-run" not in load and "secrets.DATABASE_URL" in load
    assert text.index("collector_storage_preflight.py --check") < text.index("- name: Load") < text.index("- name: Extras load") < text.index("- name: Macro load")
    extras = text.split("- name: Extras load")[1].split("- name: Macro load")[0]
    assert "steps.admission.outcome == 'success'" in extras and "!cancelled()" in extras and "--dry-run" not in extras
    assert "DATABASE_URL" not in text.split("- name: Extras dry run")[1].split("- name: Macro dry run")[0]
    assert all("${{" not in line for line in text.splitlines() if line.strip().startswith("run:"))
    assert text.count("inputs.days_back || '3'") == 4          # the first load and the extras, dry and real: a scheduled run re-reads three weekdays, so a file posted late is caught next day (inserts are idempotent)


def test_delivery_dash_for_a_universe_stock_is_missing_not_zero():
    """A trade-for-trade style dash on a universe EQ row drops that stock for the day; it is never stored as 0% delivery."""
    rows = ed.parse_delivery(raw(line("S0", deliv="-", pct="-"), *(line(s) for s in UNIVERSE[1:])), DAY, UNIVERSE, observed_at=NOW)
    assert [r["symbol"] for r in rows] == UNIVERSE[1:]


@pytest.mark.parametrize("figure", ["nan", "inf", "-inf"])
def test_delivery_refuses_non_finite_figures(figure):
    """NaN and infinity parse as floats in Python; they must be refused as impossible, not stored."""
    with pytest.raises(ed.FactError, match="impossible"):
        ed.parse_delivery(raw(line("S0", pct=figure), *(line(s) for s in UNIVERSE[1:])), DAY, UNIVERSE, observed_at=NOW)


def test_deal_key_depends_on_the_client():
    """Two deals equal in everything but the client are two rows, not one."""
    body = (DEAL_HEAD + "18-DEC-2026,ABC,Abc Ltd,Fund One,SELL,5000,251.00,-\n18-DEC-2026,ABC,Abc Ltd,Fund Two,SELL,5000,251.00,-\n").encode()
    keys = [r["key"] for r in ed.parse_deals(body, "bulk_deal", observed_at=NOW)]
    assert len(set(keys)) == 2 and not any("-" in k for k in keys)          # distinct by the client itself, not by the repeat number


def test_insert_sql_is_insert_only():
    """Facts are never overwritten: the statement targets the facts table and does nothing on a key clash."""
    assert "quant_app.exchange_daily_facts" in ed.INSERT_SQL and "DO NOTHING" in ed.INSERT_SQL and "UPDATE" not in ed.INSERT_SQL


def test_header_that_normalises_to_a_duplicate_is_refused():
    """DELIV_PER and DELIV PER both become DELIVPER; the later cell must not silently win."""
    head = HEAD.replace("DELIV_PER", "DELIV_PER, DELIV PER")
    with pytest.raises(ed.FactError, match="duplicate columns"):
        ed.parse_delivery(raw(line("S0"), head=head), DAY, None, observed_at=NOW)


def test_deal_records_must_be_as_wide_as_the_header():
    """A truncated record is a partial file, not a deal; extra empty cells are tolerated, extra data is not."""
    with pytest.raises(ed.FactError, match="cells"):
        ed.parse_deals((DEAL_HEAD + "18-DEC-2026,ABC,A,C,BUY,10,5\n").encode(), "bulk_deal", observed_at=NOW)
    with pytest.raises(ed.FactError, match="cells"):
        ed.parse_deals((DEAL_HEAD + "18-DEC-2026,ABC,A,C,BUY,10,5,-,extra\n").encode(), "bulk_deal", observed_at=NOW)
    assert len(ed.parse_deals((DEAL_HEAD + "18-DEC-2026,ABC,A,C,BUY,10,5,-,\n").encode(), "bulk_deal", observed_at=NOW)) == 1


def test_a_deal_with_a_bad_symbol_is_refused_but_no_records_lines_are_not_deals():
    """Only a recognised 'no records' line is skipped; an empty or malformed symbol on a real record stops the file."""
    for symbol in ("", "a b"):
        with pytest.raises(ed.FactError, match="bad symbol"):
            ed.parse_deals((DEAL_HEAD + f"18-DEC-2026,{symbol},A,C,BUY,10,5,-\n").encode(), "bulk_deal", observed_at=NOW)
    assert ed.parse_deals((DEAL_HEAD + "NO RECORDS\n").encode(), "bulk_deal", observed_at=NOW) == []
    with pytest.raises(ed.FactError, match="bad symbol"):
        ed.parse_deals((DEAL_HEAD + "No Records,x,,,,,,\n").encode(), "bulk_deal", observed_at=NOW)


def test_identical_deals_in_one_file_are_two_rows_with_stable_keys():
    """Two equal records are both kept (the second key is numbered) and a second read of the same file gives the same keys."""
    body = (DEAL_HEAD + "18-DEC-2026,ABC,A,C,BUY,10,5,-\n" * 3).encode()
    keys = [r["key"] for r in ed.parse_deals(body, "bulk_deal", observed_at=NOW)]
    assert len(set(keys)) == 3 and keys[1] == keys[0] + "-2" and keys[2] == keys[0] + "-3"
    assert keys == [r["key"] for r in ed.parse_deals(body, "bulk_deal", observed_at=NOW)]


def test_member_list_is_parsed_strictly():
    """Every constituent row must be whole, EQ, with a valid symbol and ISIN, none twice, and the count must be 500, or a few more after a demerger."""
    good = nifty(MEMBERS).decode()
    assert ed.parse_members(good) == set(MEMBERS)
    assert ed.parse_members(good.replace("S0,EQ,", "S0,RR,", 1)) == set(MEMBERS)          # a REIT is not series EQ
    rows = good.splitlines(keepends=True)
    stand_ins = "".join(f"Vedanta {i},Industry,DUMMYVEDL{i},EQ,DUM123A0101{i}\n" for i in range(4))
    assert ed.parse_members(good + stand_ins) == set(MEMBERS) and ed.parse_members(good + stand_ins + "Co N,Industry,N,EQ,INE9N0000015\n") == {*MEMBERS, "N"}
    for bad, why in [(rows[0] + rows[1].replace("INE", "XXX") + "".join(rows[2:]), "bad row"),
                     (good.replace(",EQ,", ",,", 1), r"bad row for 'S0' \(series ''"),
                     (good.replace(",EQ,", ",EQUITY,", 1), "bad row"),
                     (good.replace("Co S1,Industry,S1,", "Co S1,Industry,s 1,", 1), "bad row"),
                     (good + rows[1], "twice"),
                     ("".join(rows[:-20]), "members, expected"),
                     ("".join(rows[:-1]), "499 members, expected"),
                     ("".join(rows[:-1]) + stand_ins, "499 members, expected"),
                     (good + "".join(f"Co N{i},Industry,N{i},EQ,INE9{i:05d}015\n" for i in range(11)), "members, expected"),
                     (good.replace("ISIN Code", "ISIN"), "header changed"),
                     (good + "Co Z,Industry,Z,EQ\n", "cells")]:
        with pytest.raises(ed.FactError, match=why):
            ed.parse_members(bad)


def test_one_blank_isin_row_cannot_become_a_removal():
    """The old permissive parser would drop the row and the run would store a false index_drop; now the whole list is refused."""
    broken = nifty(MEMBERS).decode().replace("INE000000010", "", 1)
    base = files(DAY)
    get = lambda url: (200, broken.encode()) if url == ed.nse_industry.URL else base(url)
    with pytest.raises(ed.FactError, match="NIFTY 500 list"):
        ed.run([DAY], get=get, repo=FakeDb([("index_add", s, date(2026, 1, 1), NOW) for s in MEMBERS]), universe=MEMBERS, dry_run=False, now=NOW, today=DAY)


def test_a_refused_member_list_still_stores_the_days_files_then_fails_the_run(monkeypatch):
    """The deal files hold only the latest day, so a bad constituent list must not stop them being stored; the run still fails afterwards and writes no index events."""
    base = files(DAY)
    get = lambda url: (200, nifty(MEMBERS[:-1])) if url == ed.nse_industry.URL else base(url)
    db = FakeDb([("index_add", s, date(2026, 1, 1), NOW) for s in MEMBERS])
    with pytest.raises(ed.FactError, match="499 members"):
        ed.run([DAY], get=get, repo=db, universe=MEMBERS, dry_run=False, now=NOW, today=DAY)
    kinds = {r["kind"] for r in db.rows}
    assert {"delivery", "fo_ban", "bulk_deal"} <= kinds and not kinds & {"index_add", "index_drop"}


def test_a_bad_earlier_day_does_not_stop_today_and_is_not_written():
    """A broken file on a past day of the lookback leaves that day unwritten, but today's files (and the dated deal files) are still stored; the run then fails."""
    inner = both(files(DAY0, deals=False), files(DAY))
    get = lambda url: (200, b"") if url == ed.delivery_url(DAY0) else inner(url)
    db = FakeDb()
    with pytest.raises(ed.FactError, match=f"{DAY0}"):
        ed.run([DAY0, DAY], get=get, repo=db, universe=MEMBERS, dry_run=False, now=NOW, today=DAY)
    assert {r["trade_date"] for r in db.rows if r["kind"] == "delivery"} == {DAY} and any(r["kind"] == "bulk_deal" for r in db.rows)


def test_a_bad_dated_file_on_the_last_day_still_stores_that_days_deals():
    """The bulk and block files are overwritten the next trading day, so a bad delivery file today must not stop them (or the ban file) being read and stored."""
    base = files(DAY)
    get = lambda url: (200, raw(line("S0", pct="900"))) if url == ed.delivery_url(DAY) else base(url)
    db = FakeDb()
    with pytest.raises(ed.FactError, match=f"{DAY} delivery"):
        ed.run([DAY], get=get, repo=db, universe=MEMBERS, dry_run=False, now=NOW, today=DAY)
    kinds = {r["kind"] for r in db.rows}
    assert {"bulk_deal", "fo_ban"} <= kinds and "delivery" not in kinds


@pytest.mark.parametrize("bad_url, lost, kept", [(ed.BULK_URL, "bulk_deal", "block_deal"), (ed.BLOCK_URL, "block_deal", "bulk_deal")])
def test_one_bad_deal_file_never_costs_the_other(bad_url, lost, kept):
    """Bulk and block files are read and kept independently: a rejected one is reported, the other is stored."""
    base = files(DAY)
    block = (200, (DEAL_HEAD + f"{DAY:%d-%b-%Y},XYZ,B,C,SELL,20,6,-\n").encode())
    get = lambda url: (200, b"junk,header\n1,2\n") if url == bad_url else block if url == ed.BLOCK_URL else base(url)
    db = FakeDb()
    with pytest.raises(ed.FactError):
        ed.run([DAY], get=get, repo=db, universe=MEMBERS, dry_run=False, now=NOW, today=DAY)
    kinds = {r["kind"] for r in db.rows}
    assert kept in kinds and lost not in kinds and "delivery" in kinds


def test_a_csv_level_error_is_a_refused_file_not_a_crash():
    """A field larger than the csv module's limit raises csv.Error; it must surface as a FactError so the per-file handler records it."""
    big = b"Date,Symbol,Security Name,Client Name,Buy/Sell,Quantity Traded,Trade Price / Wght. Avg. Price,Remarks\n" + b"18-DEC-2026,IDEA,x," + b"y" * 200000 + b",BUY,1,1,\n"
    with pytest.raises(ed.FactError, match="unreadable CSV"):
        ed.parse_deals(big, "bulk_deal", observed_at=NOW)


def both(*getters):
    """A fake NSE made of several days' files: the first getter that knows a url answers."""
    def get(url):
        """Answer from the first getter that does not say 404."""
        for g in getters:
            code, body = g(url)
            if code != 404:
                return code, body
        return 404, b""
    return get


DAY0 = date(2026, 12, 17)


def test_latest_day_uses_the_live_member_list_earlier_days_the_committed_one():
    """A stock that has just joined the index gets its delivery row on the run's last day (the committed list is older); earlier days keep the committed list."""
    members = MEMBERS[1:] + ["NEWCO"]
    table = {ed.nse_industry.URL: (200, nifty(members))}
    for d in (DAY0, DAY):
        table[ed.delivery_url(d)] = (200, raw(*(line(s, day=f"{d:%d-%b-%Y}") for s in MEMBERS + ["NEWCO"])))
        table[ed.ban_url(d)] = (200, ban_file(d, "IDEA"))
    get = lambda url: table.get(url, (404, b""))
    db = FakeDb()
    ed.run([DAY0, DAY], get=get, repo=db, universe=MEMBERS, dry_run=False, now=NOW, today=DAY)
    by_day = {d: {r["symbol"] for r in db.rows if r["kind"] == "delivery" and r["trade_date"] == d} for d in (DAY0, DAY)}
    assert by_day[DAY] == set(MEMBERS[1:]) | {"NEWCO"} and by_day[DAY0] == set(MEMBERS)          # live list on the last day only; S0 left the index, NEWCO joined


def test_deal_files_are_read_once_with_the_last_day_and_unavailable_files_are_counted():
    """The latest-day deal files are read with the last day only; a 503 on a file is counted as unavailable, not as a holiday."""
    calls, inner = [], both(files(DAY0, deals=False), files(DAY))

    def get(url):
        """Remember the order of requests."""
        calls.append(url)
        return inner(url)

    out = ed.run([DAY0, DAY], get=get, repo=None, universe=MEMBERS, dry_run=True, now=NOW, today=DAY)
    assert calls.count(ed.BULK_URL) == 1 and calls.index(ed.BULK_URL) > calls.index(ed.delivery_url(DAY)) and out["per_kind"]["bulk_deal"] == 1 and out["file_status"]["bulk"] == {"ok": 1} and out["files_unavailable"] == 0
    base = files(DAY)
    flaky = lambda url: (503, b"") if url == ed.ban_url(DAY) else base(url)
    out = ed.run([DAY], get=flaky, repo=None, universe=MEMBERS, dry_run=True, now=NOW, today=DAY)
    assert out["files_unavailable"] == 1 and out["missing_days"] == 0 and "fo_ban_file" not in out["per_kind"]


def test_main_fails_when_a_required_file_does_not_answer(monkeypatch, capsys):
    """Exit 0 only when every file answered (200 or a holiday 404); an unavailable file fails a dry run and a real run alike, even if other files gave rows."""
    from datetime import datetime as real_datetime
    monkeypatch.setenv("DATABASE_URL", "")
    day = ed.weekdays_back(real_datetime.now(timezone.utc).astimezone(ed.IST).date(), 1)[0]
    monkeypatch.setattr(ed.nse_industry, "members", lambda: set(MEMBERS))
    monkeypatch.setattr(ed.ep, "make_opener", lambda: None)
    base = files(day, deals=False)
    fine, down = base, (lambda url: (503, b"") if url == ed.ban_url(day) else base(url))
    for get, expected in ((fine, 0), (down, 1), (lambda url: (503, b""), 1)):
        monkeypatch.setattr(ed.nfl, "make_get", lambda opener, g=get: g)
        assert ed.main(["--dry-run"]) == expected
    capsys.readouterr()


def test_exact_tie_between_events_goes_to_the_later_listed_and_load_events_reads_observation_time():
    """On an identical date and observation time the later listed event wins; the stored-event query returns the observation time that orders them."""
    t, d = datetime(2026, 1, 1, tzinfo=timezone.utc), date(2026, 1, 1)
    assert ed.stored_members([("index_add", "X", d, t), ("index_drop", "X", d, t)]) == set()
    sql = []

    class Repo:
        """Captures the statement and answers with one event."""

        def connect(self):
            """Connection-shaped context manager."""
            class Cur:
                def __enter__(s):
                    return s

                def __exit__(s, *a):
                    return False

                def execute(s, statement, params=None):
                    """Remember the statement."""
                    sql.append(statement)

                def fetchall(s):
                    """One stored event."""
                    return [("index_add", "X", d, t)]

            class Conn(Cur):
                def cursor(s):
                    """The cursor."""
                    return Cur()

            return Conn()

    assert ed.load_events(Repo()) == [("index_add", "X", d, t)] and "observed_at" in sql[0].split("FROM")[0]


def test_summary_counts_the_status_of_each_file():
    """The summary says per file how many days were ok, missing (404) or unavailable, so a file that is always missing cannot hide."""
    base = files(DAY, ban=None)
    out = ed.run([DAY], get=base, repo=None, universe=MEMBERS, dry_run=True, now=NOW, today=DAY)
    assert out["file_status"] == {"delivery": {"ok": 1}, "ban": {"missing": 1}, "participant_oi": {"ok": 1}, "bulk": {"ok": 1}, "block": {"ok": 1}}


def test_probe_files_shows_status_and_first_bytes_of_the_files_only_seen_on_a_trading_day():
    """The dry-run probe returns each file's status and its first 160 bytes (empty text when nothing came back)."""
    table = {ed.ARCHIVE + "content/fo/fo_secban.csv": (200, b"Securities in Ban For Trade Date 21-DEC-2026:\n1,AMBUJACEM\n"), ed.BULK_URL: (200, b"x" * 300)}
    out = ed.probe_files(lambda url: table.get(url, (503, b"")))
    assert out == {"ban_latest": [200, "Securities in Ban For Trade Date 21-DEC-2026:\n1,AMBUJACEM\n"], "bulk": [200, "x" * 160], "block": [503, ""]}


def test_main_prints_the_file_probe_only_for_a_dry_run(monkeypatch, capsys):
    """A dry run adds the file probe to its summary; a real run (fake database) does not make those extra requests."""
    from datetime import datetime as real_datetime
    day = ed.weekdays_back(real_datetime.now(timezone.utc).astimezone(ed.IST).date(), 1)[0]
    monkeypatch.setattr(ed.nse_industry, "members", lambda: set(MEMBERS))
    monkeypatch.setattr(ed.ep, "make_opener", lambda: None)
    monkeypatch.setattr(ed.nfl, "make_get", lambda opener: files(day, deals=False))
    monkeypatch.setattr(ed.fl, "Db", lambda url: FakeDb())
    monkeypatch.setenv("DATABASE_URL", "postgresql://fake")
    assert ed.main(["--dry-run"]) == 0
    assert "file_probe" in json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert ed.main([]) == 0
    printed = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert "file_probe" not in printed and printed["dry_run"] is False and printed["rows_new"] > 0


@pytest.mark.parametrize("url_of", [lambda: ed.delivery_url(DAY), lambda: ed.ban_url(DAY), lambda: ed.BULK_URL, lambda: ed.BLOCK_URL])
def test_an_empty_200_response_is_a_refused_file_not_a_skipped_one(url_of):
    """A 200 with no bytes is a broken download: the day stops with a FactError instead of storing the other files' rows."""
    base = files(DAY)
    get = lambda url: (200, b"") if url == url_of() else base(url)
    with pytest.raises(ed.FactError):
        ed.collect(DAY, get=get, universe=MEMBERS, observed_at=NOW)


def test_delivery_keeps_trades_and_turnover_when_reported_and_skips_blank_ones():
    """The same file holds NO_OF_TRADES and TURNOVER_LACS: kept in detail, a blank or dash is left out (never zero), a negative one is a FactError."""
    rows = ed.parse_delivery(raw(*(line(s) for s in UNIVERSE)), DAY, UNIVERSE, observed_at=NOW)
    assert json.loads(rows[0]["detail"]) == {"trades": 5.0, "turnover_lacs": 1.0}
    blank = raw(*(line(s).replace(", 1.0, 5,", ", -, ,") for s in UNIVERSE))
    assert all(r["detail"] is None for r in ed.parse_delivery(blank, DAY, UNIVERSE, observed_at=NOW))
    with pytest.raises(ed.FactError, match="impossible"):
        ed.parse_delivery(raw(*(line(s).replace(", 1.0, 5,", ", 1.0, -5,") for s in UNIVERSE)), DAY, UNIVERSE, observed_at=NOW)


def test_participant_oi_gives_twelve_rows_for_each_of_the_four_participants():
    """Symbol is the participant, key the column, value the contracts; the TOTAL row is checked, not stored."""
    rows = ed.parse_participant_oi(participant_file(DAY), DAY, observed_at=NOW)
    assert len(rows) == 48 and {r["symbol"] for r in rows} == {"CLIENT", "DII", "FII", "PRO"} and {r["kind"] for r in rows} == {"participant_oi"}
    got = {(r["symbol"], r["key"]): r["value"] for r in rows}
    assert got[("CLIENT", "FUTUREINDEXLONG")] == 10.0 and got[("DII", "FUTUREINDEXSHORT")] == 30.0 and got[("PRO", "OPTIONSTOCKPUTSHORT")] == 60.0
    assert all(r["trade_date"] == DAY and r["source"] == ed.SOURCE_PARTICIPANT for r in rows)


@pytest.mark.parametrize("what, make, message", [
    ("another day", lambda: participant_file(date(2026, 12, 17)), "dated"),
    ("no title", lambda: participant_file(DAY, title="Participant wise Open Interest"), "title"),
    ("bad title date", lambda: participant_file(DAY, title="Participant wise OI as on Foo 99, 2026"), "title date"),
    ("total row missing", lambda: participant_file(DAY, drop="TOTAL"), "expected"),
    ("a participant missing", lambda: participant_file(DAY, drop="FII"), "expected"),
    ("unknown client type", lambda: participant_file(DAY).replace(b"\nPro,", b"\nBroker,"), "unknown client"),
    ("participant twice", lambda: participant_file(DAY).replace(b"\nPro,", b"\nFII,"), "twice"),
    ("header changed", lambda: participant_file(DAY).replace(b"Future Index Long", b"Index Futures Long"), "header changed"),
    ("columns do not add to the total", lambda: participant_file(DAY, edit=lambda r: r["DII"].update(TOTALLONGCONTRACTS=1)), "do not add"),
    ("total is not the sum", lambda: participant_file(DAY, edit=lambda r: r["TOTAL"].update(FUTUREINDEXLONG=1)), "TOTAL"),
    ("negative figure", lambda: participant_file(DAY, edit=lambda r: r["FII"].update(FUTUREINDEXLONG=-5)), "impossible"),
    ("empty figure", lambda: participant_file(DAY).replace(b"\nPro,40,", b"\nPro,,"), "empty"),
    ("not UTF-8", lambda: b"\xff\xfe\x00bad\n", "UTF-8"),
])
def test_participant_oi_refuses_a_file_that_cannot_be_real(what, make, message):
    """Every way the file can be wrong raises a FactError naming it, so nothing partial is stored."""
    with pytest.raises(ed.FactError, match=message):
        ed.parse_participant_oi(make(), DAY, observed_at=NOW)


def test_participant_oi_total_long_must_equal_total_short():
    """Every long has a short on the other side, so a file whose totals differ is damaged even if each row adds up."""
    def bad(rows):
        """Raise DII and TOTAL longs together so each row and the TOTAL sum still add up."""
        for who in ("DII", "TOTAL"):
            rows[who]["FUTUREINDEXLONG"] += 10
            rows[who]["TOTALLONGCONTRACTS"] += 10
    with pytest.raises(ed.FactError, match="total long differs"):
        ed.parse_participant_oi(participant_file(DAY, edit=bad), DAY, observed_at=NOW)


def test_participant_oi_accepts_a_spelled_out_month_in_the_title():
    """NSE could print 'December' instead of 'Dec'; the same file is still read, and the date check still applies."""
    day = date(2026, 12, 18)
    title = "Participant wise Open Interest (no. of contracts) in Equity Derivatives as on December 18, 2026"
    assert len(ed.parse_participant_oi(participant_file(day, title=title), day, observed_at=NOW)) == 48
    with pytest.raises(ed.FactError, match="dated"):
        ed.parse_participant_oi(participant_file(day, title=title.replace("18", "17")), day, observed_at=NOW)


@pytest.mark.parametrize("edit, message", [
    (lambda r: r["FII"].__setitem__("FUTUREINDEXSHORT", r["FII"]["FUTUREINDEXSHORT"] + 10), "do not add to its total"),
    (lambda r: r["FII"].__setitem__("FUTUREINDEXLONG", r["FII"]["FUTUREINDEXLONG"] + 10), "do not add to its total"),
    (lambda r: [r["TOTAL"].__setitem__(k, r["TOTAL"][k] + 10) for k in ("FUTUREINDEXLONG", "TOTALLONGCONTRACTS")], "not the sum"),
])
def test_participant_oi_names_which_check_failed(edit, message):
    """Each arithmetic check is told apart by its own message, so one cannot hide behind another."""
    day = date(2026, 12, 18)
    with pytest.raises(ed.FactError, match=message):
        ed.parse_participant_oi(participant_file(day, edit=edit), day, observed_at=NOW)


def test_participant_oi_accepts_nses_own_one_contract_rounding_and_refuses_six():
    """The real 18 Dec 2026 file has Pro shorts 1 under their printed total; 5 off is tolerated, 6 off is damage."""
    day = date(2026, 12, 18)

    def off(n):
        """Pro's printed short total n above what its columns add to (TOTAL kept consistent)."""
        def edit(rows):
            """Raise the printed totals only."""
            for who in ("Pro", "TOTAL"):
                rows[who]["TOTALSHORTCONTRACTS"] += n
            for who in ("Pro", "TOTAL"):
                rows[who]["TOTALLONGCONTRACTS"] += n
        return edit

    assert len(ed.parse_participant_oi(participant_file(day, edit=off(1)), day, observed_at=NOW)) == 48
    assert len(ed.parse_participant_oi(participant_file(day, edit=off(5)), day, observed_at=NOW)) == 48
    with pytest.raises(ed.FactError, match="do not add"):
        ed.parse_participant_oi(participant_file(day, edit=off(6)), day, observed_at=NOW)


@pytest.mark.parametrize("fields", [("TOTALLONGCONTRACTS",), ("TOTALSHORTCONTRACTS",)])
def test_participant_oi_each_side_is_checked_on_its_own_when_the_columns_fall_short_of_the_total(fields):
    """A printed total six above what the columns add to is damage on the long side and on the short side separately."""
    day = date(2026, 12, 18)

    def edit(rows):
        """Raise one printed total in Pro and TOTAL so every other check still holds."""
        for who in ("Pro", "TOTAL"):
            rows[who][fields[0]] += 6

    with pytest.raises(ed.FactError, match="do not add"):
        ed.parse_participant_oi(participant_file(day, edit=edit), day, observed_at=NOW)


def test_participant_oi_more_shorts_than_longs_is_refused_too():
    """Total short above total long (by more than the tolerance) is damage, whichever side is bigger."""
    day = date(2026, 12, 18)

    def edit(rows):
        """Add 10 short contracts to Pro and TOTAL consistently, with no long to match."""
        for who in ("Pro", "TOTAL"):
            rows[who]["FUTUREINDEXSHORT"] += 10
            rows[who]["TOTALSHORTCONTRACTS"] += 10

    with pytest.raises(ed.FactError, match="differs"):
        ed.parse_participant_oi(participant_file(day, edit=edit), day, observed_at=NOW)


def test_an_old_file_posted_once_more_on_a_holiday_is_no_file():
    """25 Dec 2026: the delivery file of the 24th stood under the holiday's address and turned every run of three days red. On an open day, or in a year without a calendar, the same file is a fault."""
    holiday = date(2026, 12, 25)
    get = lambda url: (200, raw(*(line(s, day="24-Dec-2026") for s in UNIVERSE))) if url == ed.delivery_url(holiday) else (404, b"")
    assert ed.collect(holiday, get=get, universe=UNIVERSE, observed_at=NOW, deals=False) == ([], {"delivery": "missing", "ban": "missing", "participant_oi": "missing"})
    assert ed.closed(holiday) and not ed.closed(date(2026, 12, 24)) and not ed.closed(date(2031, 1, 1))
    broken = lambda url: (200, b"junk") if url == ed.BULK_URL else (404, b"")
    with pytest.raises(ed.FactError):
        ed.collect(holiday, get=broken, universe=UNIVERSE, observed_at=NOW)
