"""Promoters' own market trades as plain facts, on an invented list and invented files."""
import datetime as dt
import json
from contextlib import contextmanager

import pytest

import exchange_daily as ed
import promoter_trades as pt

NOW = dt.datetime(2026, 12, 27, 13, 43, tzinfo=dt.timezone.utc)
DAY = dt.date(2026, 12, 27)
WEEK = (dt.date(2026, 12, 21), DAY)


def line(number, symbol="AAA", at="22-Dec-2026 18:05:07", **over):
    """One line of the exchange's list."""
    return {"appId": str(number), "symbol": symbol, "broadcastDateTime": at, "xmlFileName": f"https://nsearchives.nseindia.in/corporate/xbrl/IT_{number}.xml", "typeOfSubmission": "Original", **over}


def answer(*lines):
    """The exchange's list."""
    return json.dumps({"data": list(lines)}).encode()


def trade(**over):
    """One trade in a file: a promoter's purchase in the market."""
    names = {v: k for k, v in pt.KEPT.items()}
    return {names[k]: v for k, v in ({"who": "Promoter and Director", "what": "Equity", "mode": "Market Purchase", "side": "Buy", "shares": "1000", "name": "A Person &amp; Sons", "from": "2026-12-18", "to": "2026-12-21", "after": "0.513"} | over).items()}


def file(*trades):
    """A disclosure in the exchange's own layout: one context a trade, with the signatory beside them."""
    body = "".join(f'<in-bse-co:{k} contextRef="Disclosure{n}">{v}</in-bse-co:{k}>\n' for n, t in enumerate(trades, 1) for k, v in t.items())
    return f'<?xml version="1.0"?><!--PIT V2.0--><xbrli:xbrl><in-bse-co:NameOfTheSignatory contextRef="MainI">Somebody Else</in-bse-co:NameOfTheSignatory>{body}<in-bse-co:SecuritiesAcquiredOrDisposedValueOfSecurity contextRef="Disclosure1" decimals="0">9</in-bse-co:SecuritiesAcquiredOrDisposedValueOfSecurity></xbrli:xbrl>'.encode()


TOLD = {"number": "7", "symbol": "AAA", "at": dt.datetime(2026, 12, 22, 18, 5, 7), "url": "", "corrects": False}


def read(*trades, **told):
    """The rows of one file."""
    return pt.parse_file(file(*trades), TOLD | told, observed_at=NOW)


def test_a_purchase_and_a_sale():
    """Shares with their sign, when it was told, the days of the trade, the share held after; no person and no typed rupees."""
    up, down = read(trade(), trade(who="Promoter  Group", mode="Market Sale", side="Sell", after="", to="soon"))
    assert (up["kind"], up["symbol"], up["trade_date"], up["value"]) == ("owner_trade", "AAA", dt.date(2026, 12, 22), 1000.0)
    assert json.loads(up["detail"]) == {"at": "18:05", "from": "2026-12-18", "to": "2026-12-21", "after": 0.513}
    assert down["value"] == -1000.0 and json.loads(down["detail"]) == {"at": "18:05", "from": "2026-12-18", "to": None, "after": None}
    assert "Person" not in str([up, down]) and "Somebody" not in str(up) and json.loads(read(trade(), corrects=True)[0]["detail"])["corrects"] is True


@pytest.mark.parametrize("other", [{"who": "Director"}, {"who": "Designated Person"}, {"who": ""}, {"mode": "Gift"}, {"mode": "Block Deal"}, {"side": "Sell"}, {"side": "Pledge"}, {"what": "Warrants"}, {"shares": "Nil"}, {"shares": "0"}, {"shares": "-5"}, {"shares": "inf"}])
def test_everything_else_is_left_out(other):
    """Another person, another way, another paper, or a number that is none: a good file without a promoter's market trade."""
    assert read(trade(**other)) == []


def test_a_trade_told_twice_has_one_key():
    """Twice in a file: one row. Told again a day later: the same key, so that a reader counts it once. Another person, size, day or company: another key."""
    assert len(read(trade(), trade(name=" a  person &amp; sons"))) == 1
    first, again = read(trade())[0], read(trade(), at=dt.datetime(2026, 12, 23, 9, 0))[0]
    assert first["key"] == again["key"] and first["trade_date"] != again["trade_date"]
    others = [read(trade(name="B"))[0], read(trade(shares="7"))[0], read(trade(**{"from": "2026-12-17"}))[0], read(trade(), symbol="BBB")[0], first]
    assert len({r["key"] for r in others}) == 5


@pytest.mark.parametrize("raw", [b"", b"<html>not found</html>", file(), file({"CategoryOfPerson": "Promoter"})])
def test_a_file_without_a_trade_is_named(raw):
    """A page, an empty file, a file whose fields have other names."""
    with pytest.raises(ed.FactError, match="disclosure 7 of AAA"):
        pt.parse_file(raw, TOLD, observed_at=NOW)


def test_the_list_oldest_first_and_only_the_exchanges_own_addresses():
    """Lines without a day, a symbol, a number or with a foreign address are left out; a correction is marked."""
    lines = [line(9, at="24-Dec-2026 09:00:00", typeOfSubmission="Revision"), line(10), line(8), line(1, at="soon"), line(2, symbol="a b"), line("x"), line(3, xmlFileName="https://example.com/a.xml"), line(4, xmlFileName=None)]
    found = pt.parse_list(answer(*lines), *WEEK)
    assert [(r["number"], r["corrects"]) for r in found] == [("8", False), ("10", False), ("9", True)] and found[0]["at"] == dt.datetime(2026, 12, 22, 18, 5, 7)


@pytest.mark.parametrize("raw", [b"<html>", b'{"data": []}', b"[]", b"{}", b'{"data": null}', b'{"data": ["x"]}', answer(line(1, at="soon"))])
def test_a_broken_list_is_no_quiet_week(raw):
    """Nothing, a page, another shape, or lines of which not one can be read."""
    with pytest.raises(ed.FactError, match="list of disclosures"):
        pt.parse_list(raw, *WEEK)


class Repo:
    """A store that remembers what it was given and answers which disclosures were read."""

    def __init__(self):
        """Nothing stored."""
        self.rows = []

    def connect(self):
        """Answers READ_SQL out of the stored rows."""
        repo = self

        class Cursor:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def execute(self, sql):
                """Only the one question is asked."""
                assert sql == pt.READ_SQL

            def fetchall(self):
                """The numbers read, run by run."""
                return [(json.loads(r["detail"]),) for r in repo.rows if r["symbol"] == "*"]

        class Conn:
            def cursor(self):
                return Cursor()

        @contextmanager
        def cm():
            yield Conn()
        return cm()


@pytest.fixture
def repo(monkeypatch):
    """The store, with the insert of `exchange_daily` going into it."""
    store = Repo()
    monkeypatch.setattr(ed, "insert", lambda where, rows: where.rows.extend(rows) or len(rows))
    return store


def exchange(lines, files, asked):
    """The exchange: its list for any week, its files by number."""
    def get(url):
        """One request."""
        asked.append(url)
        if url.startswith(pt.LIST):
            return 200, answer(*lines)
        return files.get(url.split("_")[-1].removesuffix(".xml"), (404, b""))
    return get


def test_a_run_reads_only_what_no_run_has_read(repo, monkeypatch):
    """Two files a run, stored one by one: the oldest first, the rest is left for the next run; a file that did not answer is tried again, one without a trade is named once; at the end nothing is asked twice."""
    monkeypatch.setattr(pt, "BATCH", 1)
    lines = [line(n, at=f"2{n}-Dec-2026 10:00:00") for n in (1, 2, 3, 4)]
    files = {"1": (200, file(trade())), "2": (503, b""), "3": (200, b"<html>"), "4": (200, file(trade(who="Director")))}
    asked = []
    get = exchange(lines, files, asked)
    go = lambda **kw: pt.run(get, repo, now=NOW, today=DAY, files=2, **kw)
    first = go()
    assert (first["listed"], first["read"], first["left"], first["trades"], first["rows_new"], first["unavailable"]) == (4, 1, 2, 1, 2, 1) and not first["errors"]
    files["2"] = (200, file(trade(shares="5"), trade(shares="6")))
    second = go()
    assert (second["read"], second["left"], second["trades"]) == (2, 1, 2) and second["errors"] == ["disclosure 3 of AAA: no trade in it"]
    assert go()["read"] == 1 and sorted(r["value"] for r in repo.rows if r["symbol"] != "*") == [5.0, 6.0, 1000.0]
    asked.clear()
    last = go()
    assert last["read"] == last["left"] == 0 and not last["errors"] and len(asked) == 1 and pt.already_read(repo) == {"1", "2", "3", "4"}


def test_whole_weeks_a_silent_list_and_a_dry_run():
    """8 days are two weeks that join; a list that does not answer is counted, a broken one named; a dry run reads and stores nothing."""
    asked = []
    out = pt.run(exchange([line(1)], {"1": (200, file(trade()))}, asked), None, now=NOW, today=DAY, days=8)
    assert [u.split("equities&")[1] for u in asked[:2]] == ["from_date=21-12-2026&to_date=27-12-2026", "from_date=14-12-2026&to_date=20-12-2026"]
    assert out["dry_run"] and (out["read"], out["trades"], out["rows_new"]) == (1, 1, 0)
    assert pt.run(lambda url: (None, b""), None, now=NOW, today=DAY)["unavailable"] == 1
    assert "none readable" in pt.run(lambda url: (200, answer()), None, now=NOW, today=DAY)["errors"][0]


def test_the_command_line(monkeypatch, capsys):
    """Limits, no database, the exchange's refusal, and the exit code of a good and a bad run."""
    import nse_fundamental_load as nfl
    monkeypatch.delenv("DATABASE_URL", raising=False)
    for wrong in ([], ["--dry-run", "--days", "6"], ["--dry-run", "--days", "241"], ["--dry-run", "--files", "0"], ["--dry-run", "--files", "1201"]):
        assert pt.main(wrong) == 2
    monkeypatch.setattr(nfl, "make_get", lambda opener: exchange([line(1)], {"1": (200, file(trade()))}, []))
    assert pt.main(["--dry-run"]) == 0 and json.loads(capsys.readouterr().out)["trades"] == 1
    monkeypatch.setattr(nfl, "make_get", lambda opener: exchange([line(1)], {}, []))
    assert pt.main(["--dry-run"]) == 1

    def refuse(opener):
        """The exchange says no."""
        raise nfl.NseBlocked("no")
    monkeypatch.setattr(nfl, "make_get", refuse)
    assert pt.main(["--dry-run"]) == 1
