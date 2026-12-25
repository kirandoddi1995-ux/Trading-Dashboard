"""PREREG11 on invented prices and filings: old and new files, renamed companies, ex-dates, the guess, the result by hand, the look's words."""
import csv
import datetime as dt
import io
import json
import re
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import ranked_lists as rl
import reason_guesses as rg
import results_hold as rh

N, DAYS = 70, pd.bdate_range("2016-01-04", periods=120)
NAMES = [f"S{i:03d}" for i in range(N)]


def zipped(rows):
    """One CSV in a zip, as the exchange packs it."""
    text = io.StringIO()
    writer = csv.DictWriter(text, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("x.csv", text.getvalue())
    return out.getvalue()


class Exchange:
    """The exchange's archive: 1,000 stocks AAAnnn, 120 of them with a future. `rename`: {day: (old, new)} from that day on."""

    def __init__(self, holidays=(), broken=(), few=False, rename=None):
        """What is unusual."""
        self.holidays, self.broken, self.few, self.rename, self.asked = set(holidays), set(broken), few, rename or {}, []

    def __call__(self, url):
        """One file."""
        self.asked.append(url)
        found = re.search(r"(\d{2}[A-Z]{3}\d{4})bhav|_0_0_0_(\d{8})_F", url)
        day = dt.datetime.strptime(found[1].title(), "%d%b%Y").date() if found[1] else dt.datetime.strptime(found[2], "%Y%m%d").date()
        if day in self.holidays:
            return 404, b""
        if day in self.broken:
            return 503, b""
        names = [f"AAA{i:03d}" for i in range(10 if self.few else 1000)]
        for since, (old, new) in self.rename.items():
            names = [new if n == old and day >= since else n for n in names]
        codes = {n: f"INE{i:06d}011" for i, n in enumerate(names)}
        new_style = found[1] is None
        if "/fo" in url:
            return 200, zipped([{"FinInstrmTp": k, "TckrSymb": n} if new_style else {"INSTRUMENT": k, "SYMBOL": n} for n in names[:120] for k in (("STF", "STO") if new_style else ("FUTSTK", "OPTSTK"))] + ([{"FinInstrmTp": "STO", "TckrSymb": "ONLYOPT"}] if new_style else [{"INSTRUMENT": "OPTSTK", "SYMBOL": "ONLYOPT"}]))
        head = ("TckrSymb", "SctySrs", "ISIN", "OpnPric", "ClsPric") if new_style else ("SYMBOL", "SERIES", "ISIN", "OPEN", "CLOSE")
        return 200, zipped([dict(zip(head, (n, "EQ", codes[n], 100 + day.day, 101 + day.day))) for n in names] + [dict(zip(head, (names[0], "N1", "INE999999999", 5, 5)))])


def test_both_kinds_of_file_give_prices_members_and_one_company(monkeypatch):
    """June and July 2024: the old and the new layout. A holiday is no session. A company that changes its symbol keeps one column; bonds and stocks without a future are left out."""
    door = Exchange(holidays=[dt.date(2024, 6, 17)], rename={dt.date(2024, 7, 2): ("AAA005", "NEWNAME")})
    companies, opens, closes, members = rh.read_prices(door, dt.date(2024, 6, 14), dt.date(2024, 7, 3))
    assert len(closes) == 13 and pd.Timestamp("2024-06-17") not in closes.index and closes.shape[1] == 120 and closes.notna().all().all() and members.all().all()
    assert companies.of("AAA005") == companies.of("NEWNAME") and opens.iloc[0, 0] == 114 and closes.iloc[0, 0] == 115
    assert companies.find({"symbol": "GONE", "isin": "INE000005011"}) == companies.of("NEWNAME") == companies.find({"symbol": "NEWNAME"}) and companies.find({"symbol": "GONE"}) is None
    assert door.asked[0].endswith("historical/EQUITIES/2024/JUN/cm14JUN2024bhav.csv.zip") and door.asked[1].endswith("historical/DERIVATIVES/2024/JUN/fo14JUN2024bhav.csv.zip")
    for day in (dt.date(2024, 6, 14), dt.date(2024, 7, 1)):
        assert len(rh.day_members(door, day)) == 120          # an option alone makes no member
    del door.asked[-2:]
    assert door.asked[-1].endswith("cm/BhavCopy_NSE_CM_0_0_0_20240703_F_0000.csv.zip") and sum("/fo" in u for u in door.asked) == 3          # two months and the holiday


def test_a_member_is_one_only_in_its_months():
    """A stock whose future is listed from July on counts from July."""
    class Late(Exchange):
        """AAA119 has no future in June."""
        def __call__(self, url):
            """The June futures file without it."""
            code, body = super().__call__(url)
            if "fo14JUN" in url or "fo13JUN" in url:
                with zipfile.ZipFile(io.BytesIO(body)) as z:
                    rows = [r for r in csv.DictReader(io.StringIO(z.read("x.csv").decode())) if r["SYMBOL"] != "AAA119"]
                body = zipped(rows)
            return code, body
    companies, _, closes, members = rh.read_prices(Late(), dt.date(2024, 6, 13), dt.date(2024, 7, 1))
    assert members[companies.of("AAA119")].tolist() == [False] * 12 + [True] and members[companies.of("AAA118")].all()


def test_a_file_that_is_not_what_it_should_be_ends_the_run():
    """An answer that is no holiday, a short file, a futures file with few stocks, a year with too few sessions."""
    for door, words in ((Exchange(broken=[dt.date(2024, 6, 14)]), "503"), (Exchange(few=True), "holds only 10 stocks")):
        with pytest.raises(RuntimeError, match=words):
            rh.read_prices(door, dt.date(2024, 6, 14), dt.date(2024, 6, 14))
    with pytest.raises(RuntimeError, match="unreadable"):
        rh.day_prices(lambda url: (200, b"<html>"), dt.date(2024, 6, 14))
    with pytest.raises(RuntimeError, match="names only 0"):
        rh.day_members(lambda url: (404, b""), dt.date(2024, 6, 14))
    class Lost(Exchange):
        """The price file of one session is not there; its futures file is."""
        def __call__(self, url):
            """404 for prices only."""
            return (404, b"") if "cm14JUN" in url else super().__call__(url)
    with pytest.raises(RuntimeError, match="no holiday"):
        rh.read_prices(Lost(), dt.date(2024, 6, 13), dt.date(2024, 6, 17))
    gaps = [d.date() for d in pd.bdate_range("2022-02-01", "2022-04-01")]
    with pytest.raises(RuntimeError, match="sessions in 2022"):
        rh.read_prices(Exchange(holidays=gaps), dt.date(2021, 12, 30), dt.date(2023, 1, 2))


def test_two_prices_for_one_company_on_a_day_end_the_run():
    """Two symbols with one share code on the same day cannot be one company's price."""
    class Twice(Exchange):
        """AAA001 is listed with the share code of AAA000 too."""
        def __call__(self, url):
            """The prices with the clash."""
            code, body = super().__call__(url)
            return code, body.__class__(body) if "/fo" in url else zipped([r | {"ISIN": "INE000000011"} if r["SYMBOL"] == "AAA001" else r for r in csv.DictReader(io.StringIO(zipfile.ZipFile(io.BytesIO(body)).read("x.csv").decode()))])
    with pytest.raises(RuntimeError, match="two prices"):
        rh.read_prices(Twice(), dt.date(2024, 6, 14), dt.date(2024, 6, 14))


def known(*names):
    """Companies the price files know."""
    out = rh.Companies()
    for n in names:
        out.join(n, "INE" + n)
    return out


def test_results_are_dated_by_the_meeting_and_the_first_announcement():
    """Told on the meeting's day or the next, at the first of two announcements. Not: another kind of announcement, one before the meeting or two days after, a meeting for something else, a stranger, an unreadable time. Found by share code too."""
    def met(symbol, day, purpose="Results", desc="", isin="x"):
        """One board meeting."""
        return {"bm_symbol": symbol, "sm_isin": isin, "bm_date": day, "bm_purpose": purpose, "bm_desc": desc}

    def said(symbol, when, kind="Financial Result Updates", isin="x"):
        """One announcement."""
        return {"symbol": symbol, "sm_isin": isin, "desc": kind, "an_dt": when}
    meetings = [met("AAA", "19-May-2016"), met("AAA", "19-May-2016", "Results/Dividend"), met("AAA", "25-May-2016", "Fund Raising"), met("AAA", "06-Jun-2016", "Other business", "to consider the Financial Results"),
                met("OLD", "27-May-2016", "Financial Results", isin="INEBBB"), met("CCC", "27-May-2016"), met("CCC", "10-Jun-2016"), met("ZZZ", "27-May-2016")]
    announced = [said("AAA", "19-May-2016 16:05:00", "Outcome of Board Meeting"), said("AAA", "19-May-2016 14:59:00"), said("AAA", "19-May-2016 09:00:00", "Press Release"), said("AAA", "18-May-2016 14:00:00"), said("AAA", "25-May-2016 14:00:00", "Outcome of Board Meeting"),
                 said("AAA", "07-Jun-2016 00:10:00", "Outcome of Board Meeting"), said("OLD", "28-May-2016 11:00:00", isin="INEBBB"), said("CCC", "29-May-2016 11:00:00"), said("CCC", "10-Jun-2016 11:00:00"), said("CCC", "-"), said("ZZZ", "27-May-2016 11:00:00")]
    seen = []

    def get(url):
        """The list that is asked for."""
        seen.append(url)
        return 200, json.dumps(meetings if "board-meetings" in url else announced).encode()
    listed, told, ex_dates = rh.read_lists(get, dt.date(2016, 5, 1), dt.date(2016, 12, 31), dt.date(2016, 6, 10))
    out = rh.read_results(known("AAA", "BBB", "CCC"), listed, told)
    assert {k: [t.strftime("%d %H:%M %z") for t in v] for k, v in out.items() if v} == {"AAA": ["19 14:59 +0530", "07 00:10 +0530"], "BBB": ["28 11:00 +0530"], "CCC": ["10 11:00 +0530"]}
    assert [u.split("equities")[1] for u in seen if "meetings" in u] == ["&from_date=01-05-2016&to_date=28-05-2016", "&from_date=29-05-2016&to_date=10-06-2016"] and [u for u in seen if "announcements" in u][-1].endswith("to_date=11-06-2016")          # a day longer than the meetings
    assert [u.split("equities")[1] for u in seen if "corporateActions" in u] == ["&from_date=01-05-2016&to_date=29-10-2016", "&from_date=30-10-2016&to_date=31-12-2016"] and len(ex_dates) == 2 * len(announced)


@pytest.mark.parametrize("bad", [(200, b"<html>busy</html>"), (200, b'[{"a": "cut'), (200, b"[]"), (200, b'{"error": 1}'), (None, b""), (503, b"")])
def test_a_list_that_cannot_be_read_is_asked_for_again(monkeypatch, caplog, bad):
    """A page, a cut list, an empty or refused one: the next good answer counts. When none comes, the run ends and says which days and what came."""
    waited, answers = [], [bad, bad, (200, b'[{"a": "x"}]')]
    monkeypatch.setattr(rh.time, "sleep", waited.append)
    day = dt.date(2016, 5, 1)
    assert rh._ask(lambda url: answers.pop(0), "list?x=1", day, day) == [{"a": "x"}] and waited == [5, 20] and caplog.text.count("no list") == 2
    with pytest.raises(RuntimeError, match=rf"2016-05-01 to 2016-05-01: no answer \({bad[0]}, {len(bad[1])} bytes"):
        rh._ask(lambda url: bad, "list?x=1", day, day)
    assert waited == [5, 20, 5, 20, 60]


def test_a_stray_character_in_a_text_does_not_spoil_the_list():
    """A raw line break or a byte that is no UTF-8 inside a company's words."""
    day = dt.date(2016, 5, 1)
    assert rh._ask(lambda url: (200, b'[{"desc": "one\ntwo \x96 three"}]'), "list?x=1", day, day) == [{"desc": "one\ntwo \ufffd three"}]


@pytest.mark.parametrize("words, want", [("Fv Splt Frm Rs 10 To Re 1", ("SPLIT", 0.1)), ("Fv Splt Frm Rs 10 To Rs 2", ("SPLIT", 0.2)), ("Interim Divdend - Rs 2 Per Share", ("DIVIDEND", 2.0)), ("Div-Rs 3.50 Per Share", ("DIVIDEND", 3.5)), ("Bonus 1:1", ("BONUS", 0.5)), ("Diversified Fund Meeting", None)])
def test_the_exchanges_shorthand_is_read(words, want):
    """Splits and dividends as they were written in 2016; a word that only begins like one is left alone."""
    read = rh.adj.parse_purpose(rh.plain(words))
    assert (read and (read["kind"], read.get("amount") or rh.cav._factor(read))) == want


def act(day, words):
    """One ex-date."""
    return {"ex_date": dt.date.fromisoformat(day), "purpose": words, "observed_at": 0}


def test_ex_dates_are_read_once_each():
    """The same row in two answers is one; a row without a date is none."""
    rows = [{"symbol": "AAA", "isin": "x", "exDate": "01-Jun-2016", "subject": " Fv  Splt Frm Rs 10 To Rs 2 "}, {"symbol": "AAA", "isin": "x", "exDate": "-", "subject": "Bonus 1:1"}, {"symbol": "ZZZ", "isin": "x", "exDate": "01-Jun-2016", "subject": "Bonus 1:1"}]
    assert rh.read_actions(known("AAA"), rows + rows) == {"AAA": [act("2016-06-01", "Face Value Split From Rs 10 To Rs 2")]}


@pytest.mark.parametrize("words, price, want", [
    (["Bonus 1:1"], 50.0, 0.0), (["Face Value Split (Sub-Division) - From Rs 10/- Per Share To Rs 2/- Per Share"], 20.0, 0.0), (["Bonus 1:1", "Dividend - Rs 5 Per Share"], 50.0, 0.05),
    (["Dividend - Rs 5 Per Share"], 95.0, 0.0), (["Dividend - Rs 4 Per Share", "Dividend - Rs 5 Per Share"], 95.0, 0.0), (["Interim Dividend - Rs 2 Per Share", "Final Dividend - Rs 3 Per Share"], 95.0, 0.0),
    (["Annual General Meeting"], 95.0, -0.05), ([], 40.0, -0.6), (["Scheme Of Arrangement"], 60.0, None), (["Demerger"], 60.0, None), (["Dividend - 50%"], 95.0, None), (["Annual General Meeting/Dividend"], 95.0, None), (["Dividend On Preference Shares"], 95.0, -0.05), (["Rights 1:4 @ Premium Rs 10/-"], 90.0, None), (["Bonus 1:1 And Face Value Split From Rs 10 To Rs 5"], 25.0, None)])
def test_a_days_return_with_its_ex_dates(words, price, want):
    """100 yesterday. Bonuses, splits and dividends are worked in; what cannot be is blank; a crash without an ex-date is real."""
    close = pd.DataFrame({"A": [100.0, price, price]}, index=DAYS[:3])
    step = rh.returns(close, {"A": [act("2016-01-05", w) for w in words], "UNKNOWN": [act("2016-01-05", "Bonus 1:1")]})["A"]
    assert np.isnan(step.iloc[0]) and step.iloc[2] == 0.0
    assert np.isnan(step.iloc[1]) if want is None else step.iloc[1] == pytest.approx(want)


def test_an_ex_date_without_a_session_falls_on_the_next_and_a_missing_price_waits():
    """Ex on a Saturday: Monday's return carries it. A day without a trade has no return; the next one has the whole move. An ex-date after the end is nothing."""
    close = pd.DataFrame({"A": [100.0, 100.0, 100.0, 100.0, 100.0, 50.0], "B": [100.0, 100.0, np.nan, np.nan, 90.0, 90.0]}, index=DAYS[:6])
    step = rh.returns(close, {"A": [act("2016-01-09", "Bonus 1:1"), act("2016-02-01", "Bonus 1:1")]})
    assert step["A"].iloc[1:].tolist() == [0.0] * 5 and step["B"].iloc[1:].round(6).tolist() == [0.0, 0.0, 0.0, -0.1, 0.0]


def test_an_action_during_a_halt_waits_for_the_next_trade():
    """Two actions in a halt: a dividend of 5 a share, then a 1:1 bonus. Nothing while it lasts; then 100 is two times 47.50 and 5. One that cannot be read blanks that day. After the last trade nothing counts."""
    close = pd.DataFrame({"A": [100.0, np.nan, np.nan, 47.5, 47.5], "B": [100.0, np.nan, np.nan, 47.5, 47.5], "C": [100.0, 100.0, np.nan, np.nan, np.nan], "D": [100.0, np.nan, np.nan, np.nan, 24.0]}, index=DAYS[:5])
    step = rh.returns(close, {"A": [act("2016-01-05", "Dividend - Rs 5 Per Share"), act("2016-01-06", "Bonus 1:1")], "B": [act("2016-01-05", "Demerger"), act("2016-01-06", "Bonus 1:1")], "C": [act("2016-01-06", "Bonus 1:1")],
                              "D": [act("2016-01-05", "Bonus 1:1"), act("2016-01-06", "Dividend - Rs 2 Per Share"), act("2016-01-07", "Bonus 1:1")]})
    assert step["D"].iloc[1:].round(9).tolist() == [0.0] * 4          # four of 24 and two times 2
    assert step["A"].iloc[1:].tolist() == [0.0] * 4 and step["C"].iloc[1:].tolist() == [0.0] * 4
    assert step["B"].iloc[1:].isna().tolist() == [False, False, True, False]


def market(seed=1, react=0.0, on=80, after=0.0):
    """70 members with small noise; S000 filed before session `on` and moves by `react` more; then it drifts `after` a session."""
    rng = np.random.default_rng(seed)
    step = pd.DataFrame(rng.normal(0, 0.01, (len(DAYS), N)), index=DAYS, columns=NAMES)
    step.iloc[on, 0] = react
    step.iloc[on + 2:on + 21, 0] += after
    close = 100 * (1 + step).cumprod()
    opens = close.shift().bfill()
    told = pd.DataFrame(False, index=DAYS, columns=NAMES)
    told.iloc[on, 0] = True
    return step, opens, close, pd.DataFrame(True, index=DAYS, columns=NAMES), told


def test_the_guess_is_the_side_of_the_first_reaction():
    """Up 5% is UP, down 5% DOWN, a small move nothing; nothing without a filing, for a stock that is no member, or with fewer than 60 usable members."""
    for react, want in ((0.05, 1), (-0.05, -1), (0.001, 0)):
        step, _, _, members, told = market(react=react)
        side, usable = rh.guesses(step, members, told)
        assert side.iloc[80, 0] == want and side.to_numpy().astype(bool).sum() == abs(want) and usable.iloc[80].sum() == N and not usable.iloc[59].any()
    step, _, _, members, told = market(react=0.05)
    assert not rh.guesses(step, members, told & False)[0].any().any()
    out = members.copy()
    out.iloc[80, 0] = False
    assert not rh.guesses(step, out, told)[0].any().any()
    for left, usable in ((60, True), (59, False)):
        few = members.copy()
        few.iloc[:, left:] = False
        assert rh.guesses(step, few, told)[1].any().any() == usable


def test_a_stock_that_is_no_member_does_not_move_the_average():
    """A wild outsider changes no guess."""
    step, _, _, members, told = market(react=0.05)
    members["S069"] = False
    wild = step.copy()
    wild["S069"] = 5.0 * np.arange(len(DAYS))
    told.iloc[70:100, 1:60] = True
    assert rh.guesses(wild, members, told)[0].equals(rh.guesses(step, members, told)[0])


def test_the_limit_is_one_usual_size_of_the_sixty_sessions_before():
    """By hand: own moves against the average member, their standard deviation without today."""
    step, _, _, members, told = market(react=0.05)
    others = step.drop(columns="S000")
    own = step["S000"] - step.mean(axis=1)
    usual = own.iloc[20:80].std()
    for times, want in ((1.02, 1), (0.98, 0), (-1.02, -1), (-0.98, 0)):
        step.iloc[80, 0] = (times * usual + others.iloc[80].mean() * (N - 1) / N) * N / (N - 1)
        assert rh.guesses(step, members, told)[0].iloc[80, 0] == want


def test_the_result_by_hand():
    """In at the next open, out at the close 20 sessions after the reaction, less the average usable member."""
    step, opens, close, members, told = market(react=0.05, after=0.01)
    usable = members & True
    more = rh.outcome(step, opens, close, usable, 20)
    raw = close.iloc[100] / opens.iloc[81] - 1
    assert more.iloc[80, 0] == pytest.approx((raw.iloc[0] - raw.mean()) * 100) and more.iloc[-20:].isna().all().all() and more.iloc[-21].notna().all()
    usable.iloc[80, 5] = False
    assert np.isnan(rh.outcome(step, opens, close, usable, 20).iloc[80, 5])
    assert rh.outcome(step, opens, close, usable, 20).iloc[80, 0] == pytest.approx((raw.iloc[0] - raw.drop("S005").mean()) * 100)


def test_a_stock_that_stops_trading_stays_and_an_unreadable_action_does_not():
    """The last price holds to the end; a blank return on the way blanks the result; without a price on the day of entry there is no trade."""
    step, opens, close, members, _ = market(react=0.05)
    gone = close.copy()
    gone.iloc[90:, 0] = np.nan
    s = rh.returns(gone, {})
    assert rh.outcome(s, opens, gone, members, 20).iloc[80, 0] == pytest.approx(((close.iloc[89, 0] / opens.iloc[81, 0] - 1) - (close.iloc[100] / opens.iloc[81] - 1).where(close.columns != "S000", close.iloc[89, 0] / opens.iloc[81, 0] - 1).mean()) * 100)
    for at, blank in ((100, True), (82, True), (81, False), (101, False)):
        odd = step.copy()
        odd.iloc[at, 0] = np.nan
        assert np.isnan(rh.outcome(odd, opens, close, members, 20).iloc[80, 0]) == blank
    shut = close.copy()
    shut.iloc[81, 0] = np.nan
    assert np.isnan(rh.outcome(step, opens, shut, members, 20).iloc[80, 0])


def test_nothing_after_the_reaction_changes_the_guess():
    """Cut the future off: the same guesses."""
    step, _, _, members, told = market(react=0.05)
    cut = slice(None, 81)
    assert rh.guesses(step.iloc[cut], members.iloc[cut], told.iloc[cut])[0].equals(rh.guesses(step, members, told)[0].iloc[cut])


def results(first, second, noise=0.1, n=200):
    """Daily results of one guess: `n` days from 2016 and `n` from 2021."""
    rng = np.random.default_rng(3)
    index = pd.bdate_range("2016-01-04", periods=n).append(pd.bdate_range("2021-01-01", periods=n))
    return pd.DataFrame({"A": np.concatenate([np.full(n, first), np.full(n, second)]) + rng.normal(0, noise, 2 * n)}, index=index)


def test_the_look_asks_for_the_interval_and_both_halves():
    """After 0.50% cost. One bad half is enough to fail; so is an interval that touches zero; under 120 days only a count."""
    good = rh.look(results(1.0, 1.0))
    assert good["status"] == "CANDIDATE" and good["after_cost"] == pytest.approx(0.5, abs=0.03) and good["halves"] == pytest.approx([0.5, 0.5], abs=0.03) and good["days"] == good["guesses"] == 400
    lopsided = rh.look(results(3.0, 0.45, n=100).iloc[:180])
    assert lopsided["low"] > 0 and lopsided["halves"][0] > 2 and lopsided["halves"][1] < 0 and lopsided["status"] == "NOT SHOWN"
    empty = rh.look(results(1.0, 1.0).iloc[:200])
    assert empty["low"] > 0 and np.isnan(empty["halves"][1]) and empty["status"] == "NOT SHOWN"
    assert rh.look(results(0.55, 0.55, noise=2.0))["status"] == rh.look(results(0.45, 0.45))["status"] == "NOT SHOWN"
    assert rh.look(results(1.0, 1.0, n=59)) == {"days": 118, "guesses": 118, "status": "TOO FEW DAYS"}


def test_a_day_weighs_one_however_many_guesses():
    """Twenty guesses of -5 on one day and one of +1 on each other day."""
    frame = pd.DataFrame(np.nan, index=pd.bdate_range("2016-01-04", periods=150), columns=NAMES[:20])
    frame.iloc[:, 0], frame.iloc[0] = 1.0, -5.0
    found = rh.look(frame.set_axis(pd.bdate_range("2020-10-01", periods=150)))
    assert found["after_cost"] == pytest.approx((149 - 5) / 150 - 0.5) and found["guesses"] == 169


def test_the_study_keeps_to_its_years_and_describes_beside_the_look(monkeypatch):
    """A guess outside the period is not looked at; up and down are apart; DOWN is turned round."""
    step, opens, close, members, told = market(react=-0.05, after=-0.01)
    out = rh.study(step, opens, close, members, told)
    assert out["look"] == {"days": 1, "guesses": 1, "status": "TOO FEW DAYS"} and out["described"]["down"]["guesses"] == 1 and out["described"]["up"]["guesses"] == 0
    assert out["described"]["all"]["mean"] > 10 and out["described"]["years"] == {"2016": out["described"]["all"]} and out["described"]["after_5"]["mean"] < out["described"]["all"]["mean"]
    monkeypatch.setattr(rh, "LAST", DAYS[79].date())
    assert rh.study(step, opens, close, members, told)["look"]["guesses"] == 0


def test_the_check_shows_the_data_and_no_result():
    """Counts, and big moves with the ex-dates near them; nothing about what followed a guess."""
    step, opens, close, members, told = market(react=0.05)
    step.iloc[70, 3], step.iloc[71, 4] = -0.5, 0.4
    out = rh.check(step, close, members, told, {"S003": [act(str(DAYS[70].date()), "Spin Off")], "S004": [act("2016-02-01", w) for w in ("Something New", "Annual General Meeting", "Annual General Meeting/Dividend", "Bonus 1:1", "Demerger")], "GONE": [act("2016-02-01", "Else")]})
    assert out["unread_purposes"] == [("Something New", 1), ("Annual General Meeting/Dividend", 1)] and out["sessions"] == {"2016": 120} and out["members"] == {"2016": 70.0} and out["guesses"] == {"2016": 1} and out["reactions"] == {"2016": 1} and out["without_price"] == 0
    assert out["big_moves"] == [[str(DAYS[70].date()), "S003", -0.5, ["Spin Off"]], [str(DAYS[71].date()), "S004", 0.4, []]]
    assert set(out) == {"unread_purposes", "sessions", "members", "without_price", "usable", "reactions", "guesses", "blank_returns", "big_moves"}


def test_the_command_line(monkeypatch, capsys, caplog):
    """--check never works out a result; a broken file is said and ends in 1; one of the two is required."""
    step, opens, close, members, told = market(react=0.05)
    monkeypatch.setattr(rh.nse, "make_get", lambda opener: None)
    monkeypatch.setattr(rh, "read_lists", lambda get, *days: ([], [], []))
    monkeypatch.setattr(rh, "read_prices", lambda get, a, b: (None, opens, close, members))
    monkeypatch.setattr(rh, "read_actions", lambda c, listed: {})
    monkeypatch.setattr(rh, "read_results", lambda c, listed, told: {"S000": [dt.datetime.combine(DAYS[80].date(), dt.time(10), rh.nse.IST)]})
    monkeypatch.setattr(rh, "outcome", lambda *a: pytest.fail("a result was worked out"))
    assert rh.main(["--check"]) == 0 and json.loads(capsys.readouterr().out)["guesses"] == {"2016": 1}
    monkeypatch.undo()
    monkeypatch.setattr(rh.nse, "make_get", lambda opener: None)
    monkeypatch.setattr(rh, "read_lists", lambda get, *days: ([], [], []))
    monkeypatch.setattr(rh, "read_prices", lambda get, a, b: (_ for _ in ()).throw(RuntimeError("the file of 2016 was not read")))
    assert rh.main(["--study"]) == 1 and "2016 was not read" in caplog.text
    with pytest.raises(SystemExit):
        rh.main([])


def test_the_registered_numbers_are_in_the_rules_file():
    """The words and the program agree."""
    text = " ".join((Path(rh.__file__).parent / "PREREG11_RESULTS_HOLD_2026-12-25.md").read_text(encoding="utf-8").split())
    for words in ("1 August 2015 to 4 April 2025", "1 January 2016 to 28 February 2025", "at least 1 usual size", "60 sessions before", "close 20 sessions after", "Cost: 0.50%", "blocks 21 and 63 days, 10,000 draws, seed 20261226", "Under 120 such days",
                  "2016 to 2020 and in 2021 to February 2025", "Fewer than 60 usable members", '"Financial Result Updates" or "Outcome of Board Meeting" on that day or the day after', "after 5 and 10 sessions", "before 15:00"):
        assert words in text, words
    assert (rh.PRICES, rh.FIRST, rh.LAST, rh.HALF) == ((dt.date(2015, 8, 1), dt.date(2025, 4, 4)), dt.date(2016, 1, 1), dt.date(2025, 2, 28), dt.date(2021, 1, 1))
    assert (rh.HELD, rh.ALSO, rh.COST_PCT, rh.MIN_DAYS, rh.MIN_MEMBERS, rh.BLOCKS, rh.SEED, rl.DRAWS, rg.USUAL) == (20, (5, 10), 0.50, 120, 60, (21, 63), 20261226, 10_000, 60)
