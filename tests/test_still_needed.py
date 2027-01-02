"""How long until we know: the days of each count by hand, and the list against the programs that count."""
import datetime as dt

import pytest

import careful_model
import live_paper
import paper_models
import results_rebound
import still_needed as sn
import top_three

MON = dt.date(2027, 1, 11)
BASE = sn.Count("x", 1, "models", "v1", dt.date(2027, 1, 4), 10, 8, None)


def days(*numbers, mark=None):
    """Days of January."""
    return [(dt.date(2027, 1, n), mark) for n in numbers]


def test_sessions_forwards_and_backwards():
    """Weekends and Republic Day (Tuesday 26 January) are none."""
    assert sn.ahead(dt.date(2027, 1, 8), 1) == MON and sn.ahead(dt.date(2027, 1, 25), 1) == dt.date(2027, 1, 27) and sn.ahead(MON, 0) == MON
    assert sn.between(dt.date(2027, 1, 8), MON) == 1 and sn.between(dt.date(2027, 1, 25), dt.date(2027, 1, 27)) == 1 and sn.between(MON, MON) == 0


def test_a_count_by_hand():
    """Five days of ten: the other five are Monday to Friday; a trial day before the first one is none."""
    said = sn.line(BASE, days(1, 4, 5, 6, 7, 8), MON)
    assert (said["days so far"], said["needed"], said["still needed"], said["verdict at the earliest"], said["rules"]) == ("5", "10", "5", "15 Jan 2027", "PREREG1")
    assert sn.line(BASE, days(*range(4, 9), *range(11, 16)), dt.date(2027, 1, 18))["verdict at the earliest"] == "due now"


def test_cases_that_still_run_are_not_finished():
    """With three sessions a case only the days to Tuesday are over on Monday; the end moves by three sessions."""
    said = sn.line(BASE._replace(runs=3), days(4, 5, 6, 7, 8), MON)
    assert (said["days so far"], said["still needed"], said["verdict at the earliest"]) == ("2", "8", "20 Jan 2027")


def test_only_marked_days_count_where_the_program_marks_them():
    """A day that was not followed is no progress."""
    marked = BASE._replace(marked=True)
    assert sn.line(marked, days(4, 5, mark="true") + days(6, mark="false") + days(7), MON)["days so far"] == "2" and sn.line(BASE, days(4, 4, 5), MON)["days so far"] == "2"


@pytest.mark.parametrize(("have", "today", "said"), [(5, dt.date(2027, 1, 11), "20 Jan 2027"), (0, dt.date(2027, 1, 14), "20 Jan 2027: too few days by then"), (5, dt.date(2027, 1, 21), "due now")])
def test_a_count_with_a_last_day(have, today, said):
    """The fixed day; or that it can no longer be reached; or that it has come."""
    assert sn.line(BASE._replace(look=None, last=dt.date(2027, 1, 20)), days(*range(4, 4 + have)), today)["verdict at the earliest"] == said


def test_the_last_day_comes_before_a_later_look():
    """A look after 30 days that must be taken on the 20th."""
    assert sn.line(BASE._replace(look=30, last=dt.date(2027, 1, 20)), days(4, 5, 6, 7, 8), MON)["verdict at the earliest"] == "20 Jan 2027"


def test_the_list_is_the_one_the_programs_count():
    """Names, first and last days as in the programs on this branch; the query reads dates and marks alone."""
    by = {c.version: c for c in sn.COUNTS}
    assert by[top_three.VERSION].first == top_three.BEGIN and by[top_three.VERSION].last == top_three.END and by[top_three.VERSION].runs == top_three.HOLD
    assert by[results_rebound.VERSION].first == results_rebound.BEGIN and by[results_rebound.VERSION].last == results_rebound.END and (by[results_rebound.VERSION].runs, by[results_rebound.VERSION].least) == (results_rebound.HOLD, results_rebound.DAYS)
    assert by[live_paper.VERSION].first == live_paper.START and by[careful_model.VERSION].first == careful_model.START and by[paper_models.VERSION].first == paper_models.START
    assert len({(c.lane, c.version) for c in sn.COUNTS}) == len(sn.COUNTS) and all(c.look or c.last for c in sn.COUNTS) and sn.SQL.startswith("SELECT lane, version, list_date, universe->0->>'counts' FROM ") and "members->0 <> '{}'" in sn.SQL


def test_every_count_has_a_line_even_without_a_day():
    """Nothing stored is 0, not a missing line."""
    found = sn.table([("models", top_three.VERSION, dt.date(2027, 1, 1), None)], dt.date(2027, 1, 12))
    assert len(found) == len(sn.COUNTS) and found["days so far"].tolist()[:2] == ["1", "0"]
