"""The look of PREREG18 on invented prices: what counts and when, a result by hand, both verdicts, and no figure before its day."""
import datetime as dt
import json
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

import ai_news_look as look
from swing_setups import closed_day

NAMES = [f"S{i:02d}" for i in range(80)]


def guess(symbol="S00", call="up", strength=4, **more):
    """One stored guess."""
    return {"symbol": symbol, "call": call, "strength": strength, "why": "", "kinds": ["Outcome of Board Meeting"], "by": "a", **more}


def sessions(first, count):
    """Trading days from a day on."""
    out, day = [], first
    while len(out) < count:
        if not closed_day(day):
            out.append(day)
        day += dt.timedelta(days=1)
    return out


DAYS = sessions(dt.date(2026, 9, 1), 210)
START = DAYS.index(look.START)


def bars(better=(), by=0.0, seed=1):
    """Daily bars of 80 stocks: small random steps; the stocks `better` earn `by` more every session."""
    rng, out = np.random.default_rng(seed), {}
    for name in NAMES:
        steps = rng.normal(0, 0.01, len(DAYS)) + (by if name in better else 0.0)
        close = 100 * np.cumprod(1 + steps)
        out[name] = pd.DataFrame({"Open": np.r_[100.0, close[:-1]] * 1.001, "Close": close, "Volume": 1000.0 + int(name[1:])}, index=pd.DatetimeIndex(DAYS))
    return out


def stored(count, *members):
    """The same guesses on `count` days from the first counted one on."""
    return [(day, list(members) or [guess()]) for day in DAYS[START:START + count]]


def test_what_counts_and_when_it_is_over():
    """Up or down of strength 3 or more; five sessions later, holidays left out, and the day after that the bars are there."""
    said = [guess(strength=2), guess(call="none", strength=5), guess("S01", "down", 3)]
    assert [m["symbol"] for m in look.counted(said)] == ["S01"]
    day = DAYS[START]
    over = DAYS[START + 5]
    assert look.finished([(day, said)], over) == [] and len(look.finished([(day, said)], over + dt.timedelta(days=1))) == 1 and look.finished([(day, said[:2])], dt.date(2027, 6, 1)) == []


def test_one_result_by_hand():
    """The next open to the fifth close, less the average stock; a guess without a price and a day without a session are counted as left out."""
    b = bars()
    day = DAYS[START]
    rows, left = look.results([(day, [guess("S07"), guess("GONE")]), (dt.date(2027, 1, 2), [guess()])], look.rg.frames(b), NAMES)
    whole = {n: x["Close"].iloc[START + 5] / x["Open"].iloc[START + 1] - 1 for n, x in b.items()}
    assert len(rows) == 1 and rows["more"][0] == pytest.approx(100 * (whole["S07"] - np.mean(list(whole.values())))) and left == {"days without a session": 1, "guesses without a price": 1}
    assert rows["results"][0] and rows["large"][0] and rows["jump"][0] == pytest.approx(0.0, abs=1e-9)


def test_the_verdicts():
    """Stocks that do better are found and pay; when every guess is the wrong way round nothing is shown; chance shows nothing; few days say so."""
    good = [guess("S00"), guess("S01"), guess("S02", "down")]
    found = look.look(stored(100, *good), bars(("S00", "S01"), 0.004), NAMES, 80)
    assert found["status"] == "PAYS" and found["days"] == 100 and found["tells"]["low"] > 0 and found["described"]["up"]["guesses"] == 200 and found["described"]["up"]["right"] > 0.7
    small = look.look(stored(100, *good), bars(("S00", "S01"), 0.0012), NAMES, 80)
    assert small["tells"]["mean"] < found["tells"]["mean"] and small["status"] != "PAYS"
    assert look.look(stored(100, guess("S00", "down")), bars(("S00",), 0.004), NAMES, 80)["status"] == "NOT SHOWN" and look.look(stored(100, guess("S00", "down")), bars(("S00",), 0.004), NAMES, 80)["pays"] == {"days": 0, "shown": None}
    assert look.look(stored(59), bars(), NAMES, 80)["status"] == "TOO FEW DAYS"
    json.dumps(found)


def test_later_days_change_nothing():
    """The first hundred days are the look."""
    b = bars(("S00",), 0.002)
    a, more = look.look(stored(100), b, NAMES, 80), look.look(stored(120), b, NAMES, 80)
    assert a["tells"] == more["tells"] and a["described"] == more["described"] and (more["days"], more["usable days"]) == (100, 120)


def test_a_stock_guessed_later_does_not_move_the_average():
    """A stock outside the index is held against the average and is no part of it."""
    b = bars(("S00",), 0.002)
    a = look.look(stored(100), b, NAMES, 80)
    late = [*stored(100), (DAYS[START + 100], [guess("LEFT")])]
    found = look.look(late, {**b, "LEFT": bars(("S01",), 0.02)["S01"]}, NAMES, 81)
    assert found["tells"] == pytest.approx(a["tells"]) and found["pays"] == pytest.approx(a["pays"]) and found["usable days"] == 101 and found["left out of all days"]["guesses without a price"] == 0


def test_without_the_index_there_is_no_look(monkeypatch, capsys, caplog):
    """An empty or half list of the NIFTY 500 ends the run before a price is read."""
    code, said, touched = run(monkeypatch, capsys, stored(100), DAYS[START + 105] + dt.timedelta(days=1), least=81)
    assert code == 1 and said == "" and touched == [] and "holds only 80 stocks" in caplog.text


def test_half_a_universe_is_no_average():
    """Under 95% of the stocks the look breaks off."""
    with pytest.raises(RuntimeError, match="only 80 of 90"):
        look.look(stored(100), bars(), NAMES, 90)


def run(monkeypatch, capsys, days, today, read=None, least=80):
    """`main` on this day with these stored days; (code, what was printed, prices read or not)."""
    import fundamental_load
    import momentum_paper
    import nse_industry
    import share_codes
    from contextlib import contextmanager
    touched = []

    class Db:
        """The stored days."""

        def __init__(self, url):
            """Any address."""

        @contextmanager
        def connect(self):
            """One connection."""
            yield SimpleNamespace(execute=lambda sql, args: SimpleNamespace(fetchall=lambda: [d for d in days if args[2] <= d[0] < args[3]]))

    class Clock(dt.datetime):
        """This day at noon."""

        @classmethod
        def now(cls, tz=None):
            """Noon."""
            return dt.datetime.combine(today, dt.time(12), tz)
    monkeypatch.setattr(look.dt, "datetime", Clock)
    monkeypatch.setattr(fundamental_load, "Db", Db)
    monkeypatch.setattr(look, "LEAST_MEMBERS", least)
    monkeypatch.setattr(share_codes, "read", lambda repo, day: {})
    monkeypatch.setattr(nse_industry, "members", lambda: {n: {"isin": f"INE{i:06d}010", "industry": "x", "name": n} for i, n in enumerate(NAMES)})
    monkeypatch.setattr(momentum_paper, "upstox_loader", lambda *a, **kw: None)
    monkeypatch.setattr(look.rg, "read_all", lambda keys, load: touched.append(len(keys)) or (read or bars()))
    monkeypatch.setenv("DATABASE_URL", "postgresql://x")
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "T")
    code = look.main()
    return code, capsys.readouterr().out.strip(), touched


def test_before_its_day_there_is_only_a_count(monkeypatch, capsys):
    """99 days: a count, no price read. 100: the look. On 30 June with fewer: the look too, with what there is; later days than that never."""
    end = DAYS[START + 105] + dt.timedelta(days=1)
    code, said, touched = run(monkeypatch, capsys, stored(99), end)
    assert code == 0 and json.loads(said) == {"version": look.VERSION, "status": "COUNTING", "days": 99, "needed": 100} and touched == []
    code, said, touched = run(monkeypatch, capsys, stored(100), end)
    assert code == 0 and json.loads(said)["status"] in ("NOT SHOWN", "TELLS", "PAYS") and touched == [80]
    code, said, _ = run(monkeypatch, capsys, stored(70), look.LAST + dt.timedelta(days=9))
    assert json.loads(said)["days"] == 70
    code, said, _ = run(monkeypatch, capsys, [], look.LAST)
    assert code == 0 and json.loads(said)["status"] == "TOO FEW DAYS"


def test_days_without_a_price_go_on_counting(monkeypatch, capsys):
    """100 days by the calendar, but one has no price: a count again, without a figure."""
    days = stored(99) + [(DAYS[START + 99], [guess("GONE")])]
    code, said, _ = run(monkeypatch, capsys, days, DAYS[START + 105] + dt.timedelta(days=1))
    assert code == 0 and json.loads(said) == {"version": look.VERSION, "status": "COUNTING", "days": 99, "needed": 100}


def test_a_failure_names_its_kind_only(monkeypatch, capsys, caplog):
    """The database's own words stay out of the log; without an address nothing starts."""
    import fundamental_load
    monkeypatch.setenv("DATABASE_URL", "postgresql://x")
    monkeypatch.setattr(fundamental_load, "Db", lambda url: (_ for _ in ()).throw(OSError("postgresql://secret")))
    assert look.main() == 1 and "OSError" in caplog.text and "secret" not in caplog.text
    monkeypatch.delenv("DATABASE_URL")
    assert look.main() == 2


def test_the_rules_and_the_program_agree():
    """Numbers of the rules file."""
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    rules = (root / "PREREG18_AI_READS_FILINGS_2026-12-26.md").read_text(encoding="utf-8")
    assert "blocks 5, 10 and 20 days, 10,000 draws, seed 20270118" in rules and "after 0.50% cost" in rules and "under 60" in rules and look.rl.DRAWS == 10_000 and "v1.2, 28 December 2026" in rules
    job = (root / ".github/workflows/ai-news.yml").read_text(encoding="utf-8")
    assert "python ai_news_look.py" in job and "inputs.mode == 'look' && secrets.UPSTOX_ANALYTICS_TOKEN" in job
