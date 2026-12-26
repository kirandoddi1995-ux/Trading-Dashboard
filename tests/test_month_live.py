"""PREREG15's monthly run on invented prices and an invented database: the right day, never late, once, what is held stays, accounts not public yet do not count, too few accounts."""
import datetime as dt
import json
from contextlib import contextmanager
from pathlib import Path

import pandas as pd
import pytest

import fundamentals_view as fv
import month_live as ml
import month_model as mm
import ranked_lists as rl
import results_hold as rh
from tests.test_month_model import market, shrink

RULES = Path(ml.__file__).with_name("PREREG15_MONTH_LISTS_2026-12-25.md")
DAY = dt.date(2026, 12, 31)
UTC = dt.UTC
EVENING = dt.datetime(2026, 12, 31, 14, 30, tzinfo=UTC)          # 20:00 IST


class Repo:
    """The table of lists in memory, and yearly accounts."""

    def __init__(self, filings=()):
        """Nothing stored."""
        self.lists, self.filings, self.commits = [], list(filings), 0

    @contextmanager
    def connect(self):
        """One connection."""
        yield self

    cursor = connect

    def commit(self):
        """Counted."""
        self.commits += 1

    def execute(self, sql, params=()):
        """The three statements the run may use."""
        if sql == rl.INSERT_SQL:
            lane, version, day, members, universe, at = params
            self.lists.append((lane, version, day, json.loads(members), json.loads(universe), at))
        elif sql == ml.BEFORE_SQL:
            found = sorted((x[2], x[3]) for x in self.lists if x[:2] == params) if self.lists else []
            self.found = [found[-1]] if found else []
        else:
            rows = {fv.FILINGS_SQL: self.filings}[sql]
            names = list(rows[0]) if rows else ["symbol"]
            self.description, self.found = [(n,) for n in names], [tuple(r[n] for n in names) for r in rows]
        return self

    def fetchone(self):
        """The newest list or nothing."""
        return self.found[0] if self.found else None

    def fetchall(self):
        """All rows."""
        return self.found


@pytest.fixture
def ready(monkeypatch):
    """A market of 80 stocks up to DAY, the yields given by hand."""
    shrink(monkeypatch)
    monkeypatch.setattr(mm, "BEST", 8)
    monkeypatch.setattr(mm, "KEEP", 16)
    choose = mm.choose
    monkeypatch.setattr(mm, "choose", lambda score, before, best=8, keep=16: choose(score, before, best, keep))
    t = market(start="2025-06-02", end="2026-12-31")
    companies = mm.Companies()
    companies.day("2025-06-02", [(f"SYM{c[1:]}", c) for c in t["close"].columns])
    step = rh.returns(t["close"], {})
    inside = mm.members(t["close"], t["value"], mm.rankings(t["close"].index).append(pd.DatetimeIndex([DAY])))
    monkeypatch.setattr(ml, "read_prices", lambda get, folder, day: (companies, t, step, inside, {}))
    monkeypatch.setattr(ml, "cheap", lambda repo, get, close, actions, now: pd.Series({s: float(i) for i, s in enumerate(sorted(close))}))
    return t


def test_the_last_session_of_a_month():
    """31 December 2026 is one, the 30th is not; a month's end on a weekend."""
    assert ml.next_session(DAY).month == 1 and ml.next_session(dt.date(2026, 12, 30)) == DAY
    assert ml.next_session(dt.date(2027, 1, 29)) == dt.date(2027, 2, 1)


def test_both_lists_are_stored_once(ready, tmp_path):
    """8 of 60 stocks each, by symbol, with the 100 most traded marked; the second list leans to the cheap ones; a second run changes nothing."""
    repo = Repo()
    out = ml.run(repo, None, tmp_path, DAY, EVENING, lambda: EVENING)
    assert out["stocks"] == 60 and out["lists"]["sum13"] == {"stocks": 8, "kept": 0, "large": 8} and [x[:3] for x in repo.lists] == [("models", "prereg15-sum13", DAY), ("models", "prereg15-sum14", DAY)]
    plain, cheap = (x[3] for x in repo.lists)
    assert [m["rank"] for m in plain] == list(range(1, 9)) and plain[0]["symbol"].startswith("SYM") and len(repo.lists[0][4]) == 60
    _, t, step, inside, _ = ml.read_prices(None, None, None)
    value = pd.Series({c: float(i) for i, c in enumerate(sorted(t["close"].columns))})
    both = ml.sums(step, t, inside, value)
    added = (both["sum14"] - both["sum13"]).sort_index()
    assert added.is_monotonic_increasing and added.iloc[-1] > 0 > added.iloc[0] and [m["symbol"] for m in cheap] != [m["symbol"] for m in plain]          # the dearest loses, the cheapest gains
    assert ml.run(repo, None, tmp_path, DAY, EVENING, lambda: EVENING)["lists"] == {"sum13": "stored already", "sum14": "stored already"} and len(repo.lists) == 2


def test_what_is_held_stays(ready, tmp_path):
    """Last month's stocks at places 9 to 16 stay, those behind go."""
    repo = Repo()
    ml.run(repo, None, tmp_path, DAY, EVENING, lambda: EVENING)
    score = ml.sums(*_parts(), pd.Series(dtype=float))["sum13"].rank(ascending=False)
    held = [score.index[score == n][0] for n in (9, 12, 16, 17, 40)]
    repo = Repo()
    repo.lists.append(("models", "prereg15-sum13", dt.date(2026, 11, 30), [{"company": c} for c in held], [], EVENING))
    out = ml.run(repo, None, tmp_path, DAY, EVENING, lambda: EVENING)
    now = {m["company"] for m in repo.lists[1][3]}
    assert out["lists"]["sum13"]["kept"] == 3 and set(held[:3]) <= now and not set(held[3:]) & now and len(now) == 8


def _parts():
    """What `sums` needs, from the replaced reader."""
    _, t, step, inside, _ = ml.read_prices(None, None, None)
    return step, t, inside


def test_never_after_the_next_session_began(ready, tmp_path):
    """Looked at when it is written: a run that began in time and ended late stores nothing. A dry run stores nothing at all."""
    repo = Repo()
    with pytest.raises(rl.NoList, match="too late"):
        ml.run(repo, None, tmp_path, DAY, EVENING, lambda: dt.datetime(2027, 1, 1, 3, 31, tzinfo=UTC))
    assert not repo.lists and not repo.commits
    assert ml.run(repo, None, tmp_path, DAY, EVENING, lambda: EVENING, dry=True)["lists"]["sum14"]["stocks"] == 8 and not repo.lists


def test_too_few_accounts_leave_the_second_list_out(ready, tmp_path, monkeypatch):
    """Known for half the stocks: only the first list."""
    monkeypatch.setattr(ml, "cheap", lambda repo, get, close, actions, now: pd.Series({s: 1.0 for s in sorted(close)[::2]}))
    repo = Repo()
    assert list(ml.run(repo, None, tmp_path, DAY, EVENING, lambda: EVENING)["lists"]) == ["sum13"] and len(repo.lists) == 1


def filing(symbol, basis="consolidated", eps=10.0, seen=dt.datetime(2026, 5, 20, tzinfo=UTC), end=dt.date(2026, 3, 31)):
    """One stored year."""
    return {"symbol": symbol, "period_end": end, "period_type": "annual", "basis": basis, "statement": "profit-loss", "available_at": seen, "lines": {"revenue": 500.0, "net_profit": 10.0 * eps, "eps": eps}}


def test_cheap_by_hand(monkeypatch):
    """Profit per share against the price: a 1:1 bonus since then halves it, accounts of tomorrow and of other stocks do not count, the company's own where there is no group, and what is not stored comes from the exchange."""
    asked = []

    def load(kind, symbol, get, state, now):
        """The exchange knows FAR, refuses BAD, has nothing for NONE."""
        asked.append(symbol)
        if symbol == "BAD":
            raise AttributeError("a file nobody expected")
        return ([{**filing("FAR", eps=4.0), "lines": json.dumps({"revenue": 9.0, "net_profit": 4.0, "eps": 4.0})}] if symbol == "FAR" else []), []
    monkeypatch.setattr(ml.nq, "load_company", load)
    repo = Repo(filings=[filing("AAA"), filing("BONUS"), filing("OWN", "standalone", -5.0), filing("LATE", seen=EVENING + dt.timedelta(hours=9)), filing("OTHER"), filing("OLD", seen=dt.datetime(2024, 5, 20, tzinfo=UTC), end=dt.date(2024, 3, 31))])
    bonus = {"BONUS": [{"ex_date": dt.date(2026, 9, 1), "purpose": "Bonus 1:1", "observed_at": 0}]}
    out = ml.cheap(repo, None, dict.fromkeys(("AAA", "BONUS", "OWN", "LATE", "OLD", "FAR", "BAD", "NONE"), 100.0), bonus, EVENING)
    assert out.to_dict() == pytest.approx({"AAA": 10.0, "BONUS": 5.0, "OWN": -5.0, "FAR": 4.0}) and asked == ["BAD", "FAR", "NONE"] and not repo.lists
    assert ml.cheap(Repo(), None, {"NONE": 100.0}, {}, EVENING).empty          # nothing known at all: no second list, but the first one
    monkeypatch.setattr(ml.nq, "load_company", lambda *a: (_ for _ in ()).throw(ml.nse.NseBlocked("no")))
    with pytest.raises(ml.nse.NseBlocked):
        ml.cheap(repo, None, {"FAR": 100.0}, {}, EVENING)


def test_the_newest_year_of_a_company():
    """The group's when that very year has one; a newer quarter on another basis changes nothing; only that one year; none without a March filing."""
    row = lambda end, basis, n: {"type": "Integrated Filing- Financials", "qe_Date": end, "broadcast_Date": f"{n:02d}-Oct-2026 10:00:00", "consolidated": basis, "xbrl": f"https://nsearchives.nseindia.com/corporate/xbrl/{n}.xml"}
    pick = lambda *rows: [(str(f.end), f.basis, f.url[-5:-4]) for f in ml.newest_year(json.dumps({"data": rows}).encode())]
    assert pick(row("30-SEP-2026", "Consolidated", 1), row("31-MAR-2026", "Standalone", 2), row("31-MAR-2025", "Consolidated", 3)) == [("2026-03-31", "standalone", "2")]
    assert pick(row("31-MAR-2026", "Standalone", 2), row("31-MAR-2026", "Consolidated", 4)) == [("2026-03-31", "consolidated", "4")] and pick(row("30-SEP-2026", "Consolidated", 1)) == [] and pick() == []


def test_the_days_file_must_be_there(tmp_path, monkeypatch):
    """No file of the day: no list, and nothing else is read. With it: whole quarters from about a year and a half before."""
    there, asked = [None], []
    monkeypatch.setattr(mm, "day_rows", lambda get, day: there[0])
    monkeypatch.setattr(mm, "collect", lambda get, folder, first, last: asked.append((first, last)))
    monkeypatch.setattr(mm, "ready", lambda get, folder, period, today: (period, today))
    with pytest.raises(rl.NoList, match="2026-12-31 is not there yet"):
        ml.read_prices(None, tmp_path, DAY)
    there[0] = "rows"
    assert not asked and ml.read_prices(None, tmp_path, DAY) == ((dt.date(2025, 4, 1), DAY), pd.Timestamp(DAY)) and asked == [(dt.date(2025, 4, 1), DAY)]


def test_the_workflow():
    """After each run of the exchange files' job, by its exact name; only main; storage looked at first; a failure rings the phone; by hand only as a dry run unless said otherwise."""
    folder = Path(ml.__file__).parent / ".github/workflows"
    text, other = ((folder / n).read_text(encoding="utf-8") for n in ("month-lists.yml", "exchange-daily.yml"))
    assert f'workflows: ["{other.splitlines()[0].removeprefix("name: ")}"]' in text and "refs/heads/main" in text and "schedule:\n" not in text and "run_failure_alert.py" in text
    assert text.index("collector_storage_preflight.py --check") < text.index("python month_live.py")


@pytest.mark.parametrize("now,code,runs", [(dt.datetime(2026, 12, 31, 14, 30, tzinfo=UTC), 0, [DAY]), (dt.datetime(2027, 1, 1, 0, 30, tzinfo=UTC), 0, [DAY]), (dt.datetime(2026, 12, 31, 6, 0, tzinfo=UTC), 0, []), (dt.datetime(2026, 12, 29, 15, 0, tzinfo=UTC), 0, [])])
def test_the_command_line_finds_the_day(monkeypatch, now, code, runs):
    """In the evening of the last session and in the morning after it; not at noon and not earlier in the month."""
    import exchange_probe as ep
    import fundamental_load as fl

    class Clock(dt.datetime):
        """A fixed now."""

        @classmethod
        def now(cls, tz=None):
            """The given time."""
            return now
    made = []
    monkeypatch.setattr(ml.dt, "datetime", Clock)
    monkeypatch.setattr(ep, "make_opener", lambda: None)
    monkeypatch.setattr(ml.nse, "make_get", lambda opener: None)
    repo = Repo()
    monkeypatch.setattr(fl, "Db", lambda url: repo)
    monkeypatch.setenv("DATABASE_URL", "postgresql://x")
    monkeypatch.setattr(ml, "run", lambda repo, get, folder, day, at, clock, dry: made.append(day) or {"ok": 1})
    assert ml.main([]) == code and made == runs
    monkeypatch.setattr(ml, "run", lambda *a: (_ for _ in ()).throw(rl.NoList("not there")))
    assert ml.main(["--dry-run"]) == int(now.hour < 12)          # only in the evening of the day itself a later run may still make it
    monkeypatch.setattr(ml, "run", lambda *a: (_ for _ in ()).throw(RuntimeError("broken")))
    assert ml.main(["--dry-run"]) == 1
    repo.lists = [("models", version, DAY, [], [], now) for version in ml.VERSIONS.values()]
    assert ml.main([]) == 0          # stored: nothing is read again
    monkeypatch.delenv("DATABASE_URL")
    assert ml.main([]) == 2


def test_a_months_lead_by_hand():
    """Two stocks held; one is replaced. Buying, the replacement and the last sale each cost their own side: 0.25% for a large stock, 0.50% for another."""
    days = pd.DatetimeIndex(["2025-02-28", "2025-03-31"])
    frame = lambda rows: pd.DataFrame(rows, index=days, columns=list("ABC"))
    hold, after = frame([[True, True, False], [True, False, True]]), frame([[0.10, -0.10, 0.03], [0.0, 0.5, 0.04]])
    out = ml.lead(hold, after, frame([[True] * 3] * 2), frame([[True, False, False]] * 2))
    assert out["mine"].tolist() == pytest.approx([0.0, 0.02]) and out["average"].tolist() == pytest.approx([0.01, 0.18])
    assert out["cost"].iloc[0] == pytest.approx(0.5 * 0.0025 + 0.5 * 0.005)
    second = 0.05 * 0.0025 + 0.45 * 0.005 + 0.5 * 0.005 + (0.5 * 0.0025 + 0.52 * 0.005) / 1.02          # A falls from 55% to 50%, B's 45% goes, C comes in, then all is sold
    assert out["cost"].iloc[1] == pytest.approx(second) and out["traded"].iloc[1] == pytest.approx(0.05 + 0.45 + 0.5 + 1.0)


def test_the_first_look_goes_on_or_closes(monkeypatch):
    """With a planted lead it goes on, with the opposite one it closes; another number of months is refused; it never says shown."""
    shrink(monkeypatch)
    monkeypatch.setattr(mm, "LARGE", 20)
    found = {}
    for edge in (0.004, -0.004):
        t = market(edge=0.0, start="2024-01-01", end="2027-01-08")
        step = rh.returns(t["close"], {})
        inside = mm.members(t["close"], t["value"], mm.rankings(t["close"].index))
        marks = mm.signals(step, t["value"], t["share"], inside)
        plan = sum(sign * marks[n] for n, sign in mm.SIGNS.items())
        monkeypatch.setattr(mm, "month_returns", lambda *a, p=plan, e=edge: (p * e * 10).iloc[:-1])
        found[edge] = ml.first_look(step, t, inside)
    assert found[0.004]["status"] == "GOES ON" and found[-0.004]["status"] == "CLOSED" and found[0.004]["months"] == 22 and found[0.004]["ranked"] == "2025-02-28 to 2026-11-30" and len(found[0.004]["described"]["worst_months"]) == 3 and found[0.004]["described"]["after_the_open"]["bought_others"]["trades"] > 50
    monkeypatch.setattr(ml, "RANKED", ("2025-03-01", "2026-11-30"))
    with pytest.raises(RuntimeError, match="21 months to judge, not 22"):
        ml.first_look(step, t, inside)


def test_the_open_is_held_against_the_days_average_price():
    """A is bought at 100 and trades at 98 on average; B, held before, is sold at 50 against 51; C stays and D is large. Shares not known: not counted."""
    days = pd.bdate_range("2026-01-01", periods=5)
    names = list("ABCD")
    opens = pd.DataFrame([[100.0, 50.0, 10.0, 200.0]] * 5, index=days, columns=names)
    shares = pd.DataFrame(1000.0, index=days, columns=names)
    value = opens * shares
    value.loc[days[3], ["A", "B", "C", "D"]] = [98_000.0, 51_000.0, 99_000.0, 202_000.0]
    hold = pd.DataFrame([[False, True, True, False], [True, False, True, True]], index=[days[0], days[2]], columns=names)
    large = pd.DataFrame([[False, False, False, True]] * 2, index=hold.index, columns=names)
    t = {"open": opens, "value": value, "shares": shares}
    out = ml.after_the_open(hold, t, large)
    assert out["bought_others"] == {"trades": 3, "mean": pytest.approx(-2.0 / 3), "middle": 0.0} and out["sold_others"] == {"trades": 1, "mean": pytest.approx(2.0), "middle": pytest.approx(2.0)}
    assert out["bought_large"]["mean"] == pytest.approx(1.0) and out["sold_large"] == {"trades": 0}
    shares.loc[days[3], "A"] = 0.0
    assert ml.after_the_open(hold, t, large)["bought_others"]["trades"] == 2


def test_the_first_look_waits_for_january(monkeypatch, capsys):
    """Refused before 2 January 2027; then the kept-aside period and nothing else; needs no database."""
    import exchange_probe as ep
    today = [dt.datetime(2027, 1, 1, 12, 0, tzinfo=UTC)]

    class Clock(dt.datetime):
        """A fixed now."""

        @classmethod
        def now(cls, tz=None):
            """The given time."""
            return today[0].astimezone(tz)
    asked = []
    monkeypatch.setattr(ml.dt, "datetime", Clock)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(ep, "make_opener", lambda: None)
    monkeypatch.setattr(ml.nse, "make_get", lambda opener: None)
    monkeypatch.setattr(mm, "collect", lambda get, folder, *period: asked.append(period))
    monkeypatch.setattr(mm, "ready", lambda get, folder, period: asked.append(period) or (None,) * 5)
    monkeypatch.setattr(ml, "first_look", lambda *a: {"status": "CLOSED"})
    assert ml.main(["--first-look"]) == 2 and not asked
    today[0] = dt.datetime(2027, 1, 2, 5, 0, tzinfo=UTC)
    assert ml.main(["--first-look"]) == 0 and asked == [ml.ASIDE, ml.ASIDE] and "CLOSED" in capsys.readouterr().out
    monkeypatch.setattr(ml, "first_look", lambda *a: (_ for _ in ()).throw(RuntimeError("x")))
    assert ml.main(["--first-look"]) == 1


def test_the_rules_say_what_the_code_does():
    """The names, the share of accounts and the deadline of the rules file are the code's."""
    words = RULES.read_text(encoding="utf-8")
    assert all(f"`{name}`" in words for name in ml.VERSIONS) and f"Under {ml.MIN_KNOWN:.0%} of the stocks" in words and "before 09:00 of the next weekday" in words and "31 December 2026" in words
    assert "the 22 rankings from 28 February 2025 to 30 November 2026" in words and "0.25% a side for the 100 most traded stocks of the month, 0.50% a side for all others" in words and (ml.MONTHS, ml.COST, mm.LARGE) == (22, {"large": 0.0025, "others": 0.005}, 100)


def test_the_monthly_lists_do_not_hang_on_the_balance_sheet():
    """The equity repair of 26 Dec 2026 swaps balance sheets; the earnings yield these lists use must stay the same with any of them."""
    from tests.test_fundamentals_view import rows_for
    now = dt.datetime(2026, 12, 26, tzinfo=dt.timezone.utc)
    rows = rows_for("AAA")
    prices = {"AAA": 100.0}
    whole = fv.ratio_table(rows, "consolidated", prices, as_of=now)[0]["earnings_yield"]
    other = [{**r, "source": "nse-xbrl/x", "lines": {**r["lines"], "equity": 1.0}} if r["statement"] == "balance-sheet" else r for r in rows]
    assert whole.notna().all() and any(r["statement"] == "balance-sheet" for r in rows)
    assert fv.ratio_table(other, "consolidated", prices, as_of=now)[0]["earnings_yield"].equals(whole)
