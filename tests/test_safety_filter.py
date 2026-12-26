"""Safety notes: invented rows, every threshold worked out by hand (no network, no database)."""
import datetime as dt
from contextlib import contextmanager
from decimal import Decimal

import pytest

import safety_filter as sf

TODAY = dt.date(2026, 12, 22)


def delivery(symbol="AAA", n=20, *, last=None, pct=50.0, traded=1_000_000, price=100.0, trades=10_000, end=TODAY):
    """`n` normal sessions ending the day before `end`, with a tiny alternation so nothing is constant, then one on `end` with the `last` overrides."""
    rows = []
    for i in range(n + 1):
        spec = {"pct": pct + (1 if i % 2 else -1), "traded": traded * (1.05 if i % 2 else 0.95), "price": price, "trades": trades}
        if i == n:
            spec = {"pct": pct, "traded": traded, "price": price, "trades": trades, **(last or {})}
        rows.append({"kind": "delivery", "symbol": symbol, "trade_date": end - dt.timedelta(days=n - i), "key": "", "value": spec["pct"], "qty": spec["traded"] * spec["pct"] / 100,
                     "detail": {"trades": spec["trades"], "turnover_lacs": spec["traded"] * spec["price"] / 1e5}})
    return rows


def ban_file(day=TODAY, *names):
    """The marker of one ban file and the stocks in it."""
    return [{"kind": "fo_ban_file", "symbol": "*", "trade_date": day, "key": "", "value": None, "qty": None, "detail": {}}] + [
        {"kind": "fo_ban", "symbol": n, "trade_date": day, "key": "", "value": None, "qty": None, "detail": None} for n in names]


def bulk(client, side, day=TODAY, symbol="AAA"):
    """One bulk deal."""
    return {"kind": "bulk_deal", "symbol": symbol, "trade_date": day, "key": client + side, "value": 100.0, "qty": 1, "detail": {"client": client, "side": side}}


def lists(**named):
    """Every market-wide list, empty unless named (GSM, LTASM, STASM, ESM, INSOLVENCY, SERIES, band, limit, results, ex_dates)."""
    return ([{"kind": "surveillance", "key": k, "detail": named.get(k)} for k in (*sf.WATCHLISTS, "SERIES")]
            + [{"kind": "price_band", "key": "", "detail": named.get("band")}, {"kind": "mwpl", "key": "", "detail": named.get("limit")}, {"kind": "results_date", "key": "", "detail": named.get("results")}, {"kind": "ex_date", "key": "", "detail": named.get("ex_dates")}])


def run(facts=(), volumes=(), actions=(), entry=100.0, symbol="AAA", key="NSE_EQ|INE1", today=TODAY, listed=None):
    """The two text cells for one candidate."""
    out = sf.check({"symbol": symbol, "key": key, "entry": entry}, {"facts": list(facts), "volumes": list(volumes), "actions": list(actions), "lists": lists() if listed is None else listed}, today)
    return out["look twice"], out["not checked"]


BIG = {"traded": 4_000_000}      # 4 million shares at 100 = 40 crore a day


def test_a_normal_liquid_stock_has_nothing_to_say():
    """40 crore a day, usual delivery, a fresh ban file without it: both cells empty."""
    assert run(delivery(**BIG) + ban_file()) == ("", "")


def test_a_stock_outside_the_delivery_file_is_not_checked_never_clean():
    """No delivery row, no volumes, no ban file, no instrument key: each gap is named and nothing is called clean."""
    assert run(key="") == ("", "turnover, F&O ban, delivery")
    assert run(delivery(symbol="BBB", **BIG) + ban_file()) == ("", "turnover, delivery")


def test_turnover_floor_uses_the_exchange_figure_then_stored_volume():
    """10 crore a day is thin; exactly 20 is not. Without delivery rows, 5 days of 100,000 shares at 100 make 1 crore; 4 days are too few; another stock's volume is ignored."""
    assert run(delivery(traded=1_000_000) + ban_file())[0] == "thin: about 10.0 crore a day"
    level = [{**r, "detail": {**r["detail"], "turnover_lacs": 2000.0}} for r in delivery(**BIG)]
    assert "thin" not in run(level + ban_file())[0]
    volumes = [{"instrument_key": "NSE_EQ|INE1", "trade_date": TODAY - dt.timedelta(days=i), "max_captured_volume": 100_000} for i in range(5)]
    assert run(ban_file(), volumes) == ("thin: about 1.0 crore a day", "delivery")
    assert run(ban_file(), volumes[:4])[1] == "turnover, delivery"
    assert run(ban_file(), [{**v, "instrument_key": "NSE_EQ|OTHER"} for v in volumes])[1] == "turnover, delivery"


def test_old_turnover_is_not_checked_and_a_fresh_volume_history_steps_in():
    """A history ending 5 days ago still speaks, 6 days ago does not; stale delivery falls back to fresh volumes, and both stale leave the gap open."""
    def volumes(age):
        """Five days of volume, the newest `age` days old."""
        return [{"instrument_key": "NSE_EQ|INE1", "trade_date": TODAY - dt.timedelta(days=age + 4 - i), "max_captured_volume": 100_000} for i in range(5)]
    old = delivery(**BIG, end=TODAY - dt.timedelta(days=6)) + ban_file()
    assert "turnover" not in run(delivery(**BIG, end=TODAY - dt.timedelta(days=5)) + ban_file())[1] and run(old)[1] == "turnover, delivery"
    assert run(old, volumes(5)) == ("thin: about 1.0 crore a day", "delivery") and run(old, volumes(6))[1] == "turnover, delivery"


def test_turnover_is_the_last_twenty_sessions_only():
    """Heavy days more than 20 sessions back do not hide that the stock trades 10 crore a day now."""
    rows = delivery(n=24, traded=1_000_000)
    busy = [{**r, "detail": {**r["detail"], "turnover_lacs": 100_000.0}} for r in rows[:5]] + rows[5:]
    assert "thin: about 10.0 crore a day" in run(busy + ban_file())[0]


def test_a_low_price_is_named_at_the_line():
    """49.99 is under 50; 50 is not."""
    assert "price under 50" in run(delivery(**BIG) + ban_file(), entry=49.99)[0] and "price" not in run(delivery(**BIG) + ban_file(), entry=50.0)[0]


def test_only_the_newest_and_recent_ban_file_counts():
    """In today's file: named. Only in yesterday's file, gone today: not named. On a trading day, or in a year without a calendar, only the day's own file counts; on a closed day the newest one does, up to 5 days back."""
    base = delivery(**BIG)
    assert run(base + ban_file(TODAY, "AAA"))[0] == "F&O ban: no new futures or options"
    assert run(base + ban_file(TODAY - dt.timedelta(days=1), "AAA") + ban_file(TODAY, "BBB")) == ("", "")
    assert run(base + ban_file(TODAY - dt.timedelta(days=1), "AAA")) == ("", "F&O ban")          # a trading day has its own list: yesterday's does not count
    unknown = dt.date(2099, 1, 5)
    assert [run(delivery(**BIG, end=unknown) + ban_file(unknown - dt.timedelta(days=back), "AAA"), today=unknown)[1] for back in (0, 1)] == ["", "F&O ban"]
    saturday = dt.date(2026, 12, 26)
    for back, answer in ((5, "banned"), (6, "not checked")):          # a closed day: the last list, up to five days back
        note, missing = run(delivery(**BIG, end=saturday) + ban_file(saturday - dt.timedelta(days=back), "AAA"), today=saturday)
        assert ("F&O ban" in note, "F&O ban" in missing) == ((True, False) if answer == "banned" else (False, True))


def test_a_delivery_jump_matters_only_when_the_price_did_not_rise():
    """Delivery near 50% (sd about 1) jumps to 60%. Price flat or down: named. Price up 0.5% or more: real buying is possible, not named. 52% is no jump."""
    for price, hit in ((100.0, True), (97.0, True), (100.4, True), (100.6, False)):
        assert ("delivery jumped" in run(delivery(last={"pct": 60.0, "price": price}, **BIG) + ban_file())[0]) is hit
    assert run(delivery(last={"pct": 52.0}, **BIG) + ban_file())[0] == ""


def test_the_day_is_compared_with_the_session_before_it_not_with_an_older_one():
    """The price climbed from 80 to 100 over the month and stood still on the newest day: the delivery jump is still named."""
    days = delivery(last={"pct": 60.0}, **BIG)
    for i, r in enumerate(days[:-1]):
        r["detail"] = {**r["detail"], "turnover_lacs": r["detail"]["turnover_lacs"] * (0.8 + 0.2 * i / 19)}
    assert run(days + ban_file())[0].startswith("delivery jumped")


def test_circular_volume_needs_heavy_volume_small_trades_and_a_flat_price():
    """Three times the volume in six times the trades at the same price: named. The same with a 1% move, or with bigger trades than usual, is not."""
    heavy = {"traded": 12_000_000, "trades": 60_000}
    assert run(delivery(last=heavy, **BIG) + ban_file())[0] == "heavy volume in small trades with no price move"
    assert run(delivery(last={**heavy, "price": 101.0}, **BIG) + ban_file())[0] == ""
    assert run(delivery(last={**heavy, "price": 99.0}, **BIG) + ban_file())[0] == ""
    assert run(delivery(last={**heavy, "trades": 20_000}, **BIG) + ban_file())[0] == ""


def test_too_few_sessions_or_an_old_file_leave_delivery_unchecked():
    """15 earlier sessions are enough, 14 are not. A newest row 6 days old says nothing about today; rows without trades or turnover are skipped, never read as zero."""
    jump = {"pct": 60.0}
    assert run(delivery(n=15, last=jump, **BIG) + ban_file())[1] == "" and run(delivery(n=14, last=jump, **BIG) + ban_file())[1] == "delivery"
    assert run(delivery(last=jump, end=TODAY - dt.timedelta(days=6), **BIG) + ban_file())[1] == "turnover, delivery"
    assert run(delivery(last=jump, end=TODAY - dt.timedelta(days=5), **BIG) + ban_file())[1] == ""
    bare = [{**r, "detail": None} for r in delivery(**BIG)]
    assert sf.delivery_days(bare) == [] and run(bare + ban_file())[1] == "turnover, delivery"


def test_history_is_the_twenty_sessions_before_the_newest():
    """Older sessions at 90% delivery must not hide a jump from 50 to 60: only the last 20 before the newest day are the yardstick."""
    old = [{**r, "trade_date": r["trade_date"] - dt.timedelta(days=30), "value": 90.0, "qty": 3_600_000} for r in delivery(**BIG)]
    assert "delivery jumped" in run(old + delivery(last={"pct": 60.0}, **BIG) + ban_file())[0]


def test_a_history_that_never_varies_has_no_spread_and_raises_nothing():
    """Identical days: standard deviation 0, so no jump is claimed."""
    flat = [{**r, "value": 50.0, "qty": 2_000_000, "detail": {"trades": 10_000, "turnover_lacs": 4000.0}} for r in delivery(**BIG)]
    assert run(flat + ban_file()) == ("", "")


def test_one_client_on_both_sides_the_same_day_is_named():
    """Same client, same day, both sides (name case and spaces aside): named. Different days, different clients, another stock, a blank name, or 6 days ago: not."""
    base = delivery(**BIG) + ban_file()
    y = TODAY - dt.timedelta(days=1)
    assert run(base + [bulk("Abc Ltd", "BUY"), bulk(" ABC LTD ", "SELL")])[0] == "one client bought and sold in bulk"
    for deals in ([bulk("A", "BUY"), bulk("A", "SELL", y)], [bulk("A", "BUY"), bulk("B", "SELL")], [bulk("A", "BUY", symbol="BBB"), bulk("A", "SELL", symbol="BBB")],
                  [bulk("", "BUY"), bulk("", "SELL")], [bulk("A", s, TODAY - dt.timedelta(days=6)) for s in ("BUY", "SELL")]):
        assert run(base + deals)[0] == ""


def test_every_market_wide_list_speaks_for_its_own_stock():
    """Surveillance names and stages, trade-for-trade and small-company series, narrow bands (5 yes, 10 no, 0 = none fixed), limits from 85%, results days. Another stock on the lists changes nothing."""
    base = delivery(**BIG) + ban_file()
    def note(**named):
        """The notes with these lists."""
        return run(base, listed=lists(**named))
    assert note(GSM={"AAA": "2"}, STASM={"AAA": "1"}) == ("on the GSM list (stage 2); on the short-term ASM list (stage 1)", "")
    assert note(SERIES={"AAA": "BE"})[0] == "series BE: delivery only, no same-day exit" and note(SERIES={"AAA": "SM"})[0].startswith("series SM: small-company")
    assert note(band={"AAA": 5})[0] == "5% circuit: a stop may not fill" and note(band={"AAA": 10})[0] == note(band={"AAA": 0})[0] == ""
    assert note(limit={"AAA": 85.0})[0] == "85% of the F&O limit used: ban risk" and note(limit={"AAA": 84.9})[0] == ""
    assert note(results={"AAA": ["2026-12-20", "2026-12-21", "2026-12-24", "2026-12-29", "2026-12-30"], "BBB": ["2026-12-23"]})[0] == "results 21 Dec; results 24 Dec; results 29 Dec"          # yesterday to 7 days ahead
    assert note(GSM={"BBB": "2"}, SERIES={"BBB": "BE"}, band={"BBB": 2}, limit={"BBB": 99.0}) == ("", "")


def test_a_missing_list_is_a_gap_not_a_pass():
    """No lists and no results calendar: all five are named as not checked; one missing surveillance list is enough."""
    base = delivery(**BIG) + ban_file()
    assert run(base, listed=[]) == ("", "surveillance, circuit band, F&O limit, results date, ex-dates")
    assert run(base, listed=[r for r in lists() if r["key"] != "ESM"])[1] == "surveillance"


def test_ex_dates_come_from_the_exchange_calendar_for_the_days_that_matter():
    """Yesterday to four days ahead, in the exchange's words, cut at 60 characters; another stock's is not named; the older per-stock table is not read twice."""
    days = {"AAA": [["2026-12-20", "Early"], ["2026-12-21", "Demerger"], ["2026-12-26", "Bonus 1:1 " + "x" * 80], ["2026-12-27", "Late"]], "BBB": [["2026-12-22", "Other"]]}
    acts = [{"isin": "INE1", "action_type": "Bonus", "ex_date": dt.date(2026, 12, 26)}]
    assert run(delivery(**BIG) + ban_file(), actions=acts, listed=lists(ex_dates=days)) == ("ex-date 21 Dec: Demerger; ex-date 26 Dec: Bonus 1:1 " + "x" * 50, "")


def test_without_a_fresh_calendar_ex_dates_are_not_checked_but_a_known_one_is_still_named():
    """The per-stock table reads few stocks: its row is shown, silence is never clean. Another ISIN's is not shown."""
    acts = [{"isin": "INE1", "action_type": "Bonus", "ex_date": dt.date(2026, 12, 24)}, {"isin": "INE2", "action_type": "Split", "ex_date": dt.date(2026, 12, 23)}]
    without = [r for r in lists() if r["kind"] != "ex_date"]
    assert run(delivery(**BIG) + ban_file(), actions=acts, listed=without) == ("bonus ex-date 24 Dec", "ex-dates")
    assert run(delivery(**BIG) + ban_file(), actions=acts, listed=without, key="") == ("", "ex-dates")


def test_numbers_from_the_database_may_be_decimal():
    """psycopg returns Decimal for numeric columns; infinity, text, zero, bool and None are not numbers here."""
    assert sf._num(Decimal("1.5")) == 1.5 and [sf._num(v) for v in (None, True, "x", 0, -1, float("inf"), float("nan"))] == [None] * 7


def test_costs_shrink_the_win_and_grow_the_loss():
    """100 / 95 / 110 is 2.0 before costs. By hand on 1,000 shares: buy 100,000 costs 192.37 (20 brokerage and 3.17 charges, +18% GST; 100 STT, 15 stamp, 50 slippage), sell at 110,000 costs 212.71, sell at 95,000 costs 189.65:
    (10,000 - 192.34 - 212.71) / (5,000 + 192.34 + 189.65)."""
    def order(value, stamp, dp):
        """One order by hand."""
        return (20 + value * 0.0000317) * 1.18 + value * (0.001 + 0.0005 + stamp) + dp
    win = 10_000 - order(100_000, 0.00015, 0) - order(110_000, 0, 20)
    loss = 5_000 + order(100_000, 0.00015, 0) + order(95_000, 0, 20)
    assert sf.after_costs(100, 95, 110) == pytest.approx(win / loss, abs=1e-4) and sf.after_costs(100, 95, 110) < 1.85
    assert sf.after_costs(1000, 950, 1100) == pytest.approx(sf.after_costs(100, 95, 110), abs=1e-4)


def test_the_live_note_covers_every_side_of_the_levels():
    """Stop 95, entry 100, target 110. The lines themselves count as reached; 4.5% above is too far; no quote says so."""
    row = {"entry": 100.0, "stop": 95.0, "target": 110.0}
    def note(last):
        """The note for one price."""
        return sf.live_note(row, {"last": last})
    assert note(95.0).startswith("at or below the stop") and note(110.0).startswith("at or above the target")
    assert note(104.5) == "+4.5% from the entry: too far to chase" and note(104.4) == "+4.4% from the entry" and note(96.0) == "-4.0% from the entry"
    assert sf.live_note(row, None) == sf.live_note(row, {"unavailable": "x"}) == note(float("nan")) == "no live price"


def test_the_expiry_line_knows_its_own_limit():
    """Tuesday 22 Dec 2026 is an expiry, Monday the day before it, Wednesday nothing. In 2027 the January monthly one is Monday the 25th (the 26th is a holiday); in 2028 it says it does not know."""
    assert sf.expiry_note(TODAY).startswith("NIFTY expiry today") and sf.expiry_note(dt.date(2026, 12, 21)) == "NIFTY expiry is tomorrow." and sf.expiry_note(dt.date(2026, 12, 23)) == ""
    assert sf.expiry_note(dt.date(2027, 1, 25)).startswith("NIFTY expiry today") and sf.expiry_note(dt.date(2027, 1, 26)) == ""
    assert "not known" in sf.expiry_note(dt.date(2028, 1, 1)) and "not known" not in sf.expiry_note(dt.date(2027, 12, 31))


@pytest.mark.parametrize(("day", "words"), [
    (dt.date(2027, 3, 31), "swap stocks on 31 Mar"), (dt.date(2027, 3, 29), "swap stocks on 31 Mar"), (dt.date(2027, 3, 1), ""), (dt.date(2027, 3, 28), ""),
    (dt.date(2027, 2, 26), "MSCI"), (dt.date(2027, 2, 22), "MSCI"), (dt.date(2027, 2, 19), ""), (dt.date(2026, 12, 31), ""), (dt.date(2028, 3, 31), "")])
def test_the_days_around_an_index_change_carry_a_note(day, words):
    """The last three sessions of March, the last five of February; not a Sunday, another month, or a year without a holiday list."""
    note = sf.index_note(day)
    assert words in note and bool(note) == bool(words)


def notice(weight, what, day=TODAY, symbol="AAA"):
    """One stored piece of company news."""
    return {"kind": "notice", "symbol": symbol, "trade_date": day, "key": what, "value": Decimal(weight), "qty": None, "detail": {"what": what, "at": "18:00"}}


def test_company_news_is_repeated_as_long_as_its_weight_says():
    """Loud news 30 days, quieter news 7, weight 0 never, another stock's never; twice the same thing is said once with its newest day; a row without words is skipped."""
    def ago(days):
        """That many days before today."""
        return TODAY - dt.timedelta(days=days)
    facts = [notice(2, "late", ago(30)), notice(2, "old", ago(31)), notice(1, "asked", ago(7)), notice(1, "forgotten", ago(8)), notice(0, "won an order"), notice(2, "other", symbol="BBB"),
             notice(2, "auditor", ago(3)), notice(2, "auditor", ago(1)), {**notice(2, "x"), "detail": None}]
    assert sf.company_news(facts, "AAA", TODAY) == ["auditor (21 Dec)", "asked (15 Dec)", "late (22 Nov)"]
    assert run(delivery(**BIG) + ban_file() + [notice(2, "the auditor resigned")]) == ("the auditor resigned (22 Dec)", "")


@pytest.mark.parametrize(("days", "gap"), [([{"day": TODAY - dt.timedelta(days=5)}], ""), ([{"day": TODAY - dt.timedelta(days=6)}], "company news"), ([{"day": None}], "company news"), ([], "company news")])
def test_no_news_of_any_stock_means_not_checked(days, gap):
    """The load stopped: silence would look clean."""
    out = sf.check({"symbol": "AAA", "key": "NSE_EQ|INE1", "entry": 100.0}, {"facts": delivery(**BIG) + ban_file(), "volumes": [], "actions": [], "lists": lists(), "news_day": days}, TODAY)
    assert out["not checked"] == gap


class Repo:
    """Records what is asked and serves one row per query."""

    def __init__(self):
        """Nothing asked yet."""
        self.log = []

    def ensure_schema(self):
        """The role and schema check."""
        self.log.append("checked")

    @contextmanager
    def connect(self):
        """A connection that is its own cursor."""
        yield self

    def execute(self, sql, params=None):
        """Keep the call."""
        self.log.append((sql, params))
        self.description = [("a",), ("b",)]
        return self

    def fetchall(self):
        """One invented row."""
        return [(1, 2)]


def test_the_reader_checks_the_role_then_reads_only_with_bound_values():
    """Role check first, READ ONLY next, then seven SELECTs whose stock names travel as parameters; 45 days back; ex-dates from yesterday to 4 days ahead."""
    repo = Repo()
    out = sf.read_facts(repo, ["AAA"], ["NSE_EQ|INE1", "bad"], TODAY)
    assert repo.log[:2] == ["checked", ("SET TRANSACTION READ ONLY", None)] and out == {k: [{"a": 1, "b": 2}] for k in ("facts", "volumes", "actions", "lists", "quarters", "holders", "news_day")}
    since = dt.date(2026, 11, 7)
    assert repo.log[2:] == [(sf.FACTS_SQL, (since, ["AAA"])), (sf.VOLUME_SQL, (["NSE_EQ|INE1", "bad"], since)),
                            (sf.ACTIONS_SQL, (["INE1"], dt.date(2026, 12, 21), dt.date(2026, 12, 26))),
                            (sf.LISTS_SQL, (dt.date(2026, 12, 17),)), (sf.QUARTERS_SQL, (["AAA"], TODAY - dt.timedelta(days=580))), (sf.HOLDERS_SQL, (["AAA"], TODAY - dt.timedelta(days=300))), (sf.NEWS_DAY_SQL, ())]
    assert all(q.startswith("SELECT") for q in (sf.FACTS_SQL, sf.VOLUME_SQL, sf.ACTIONS_SQL, sf.LISTS_SQL, sf.QUARTERS_SQL, sf.HOLDERS_SQL, sf.NEWS_DAY_SQL)) and "'results_date'" in sf.LISTS_SQL


def test_one_stock_is_cut_out_of_the_lists_in_the_database():
    """The same query with the detail cut down to the one stock, its name bound as a parameter before the date; its quarters and owners are not read; `check` is `reasons` joined."""
    repo = Repo()
    sf.read_facts(repo, ["AAA"], ["NSE_EQ|INE1"], TODAY, only="AAA")
    asked = [q for q, _ in repo.log[1:]]
    assert sf.QUARTERS_SQL not in asked and sf.HOLDERS_SQL not in asked and sf.LISTS_SQL not in asked
    assert (sf.ONE_LIST_SQL, ("AAA", "AAA", dt.date(2026, 12, 17))) in repo.log and sf.ONE_LIST_SQL != sf.LISTS_SQL and sf.ONE_LIST_SQL.count("%s") == 3 and sf.ONE_LIST_SQL.index("detail -> %s") < sf.ONE_LIST_SQL.index("trade_date >= %s")
    stored = {"facts": ban_file(), "volumes": [], "actions": [], "lists": [{"kind": "surveillance", "key": "GSM", "detail": {"AAA": "1"}}]}
    row = {"symbol": "AAA", "key": "", "entry": 40.0}
    notes, gaps = sf.reasons(row, stored, TODAY)
    assert notes == ["on the GSM list (stage 1)", "price under 50"] and "surveillance" in gaps and sf.check(row, stored, TODAY) == {"look twice": "; ".join(notes), "not checked": ", ".join(gaps)}


def chain(day=TODAY, symbol="AAA", **detail):
    """One stored day of F&O figures: contracts expire Tuesday 29 Dec, strikes far away unless given."""
    return {"kind": "fo_chain", "symbol": symbol, "trade_date": day, "key": "", "value": None, "qty": None, "detail": {"spot": 1000.0, "option_expiry": "2026-12-29", "future_expiry": "2026-12-29", "call_wall": 1200, "put_wall": 800, "max_pain": 1100, **detail}}


def test_the_last_four_sessions_before_expiry_are_named():
    """Christmas is a holiday: from Wednesday 23 Dec to Tuesday 29 Dec there are 23, 24, 28, 29 = 4 sessions; from Tuesday 22 there are 5. On the day itself it is still said, after it the old figures say nothing."""
    note = "its futures and options expire 29 Dec: settled in shares, so the margin rises before it"
    days = {dt.date(2026, 12, 22): [], dt.date(2026, 12, 23): [note], dt.date(2026, 12, 29): [note], dt.date(2026, 12, 30): []}
    for today, said in days.items():
        assert sf.near_expiry([chain(today - dt.timedelta(days=1))], "AAA", today) == said, today
    assert sf.near_expiry([chain(dt.date(2026, 12, 24), option_expiry=None, call_wall=1000)], "AAA", dt.date(2026, 12, 28)) == [note.replace("futures and options", "futures")]
    split = chain(dt.date(2026, 12, 24), option_expiry="2027-01-25", call_wall=1000)          # only the future ends now: no word on strikes
    assert sf.near_expiry([split], "AAA", dt.date(2026, 12, 28)) == [note.replace("futures and options", "futures")]
    assert sf.near_expiry([chain(dt.date(2026, 12, 24), future_expiry="2027-01-25")], "AAA", dt.date(2026, 12, 28)) == [note.replace("futures and options", "options")]


def test_a_price_on_a_heavy_strike_is_named_in_those_sessions_only():
    """1,010 against a last close of 1,000 is exactly 1%; 1,011 is not near. The nearer of two heavy strikes is named; max pain is no heavy strike and has its own words. A week earlier it is not said."""
    late, early = dt.date(2026, 12, 24), dt.date(2026, 12, 21)
    assert sf.near_expiry([chain(call_wall=1010)], "AAA", late)[1] == "last close within 1% of the heavy 1,010 strike: the price can stick there until expiry"
    assert "heavy 995" in sf.near_expiry([chain(call_wall=1010, put_wall=995, max_pain=1000)], "AAA", late)[1] and "the 1,005 strike where open options lose the most (max pain)" in sf.near_expiry([chain(max_pain=1005)], "AAA", late)[1] and "995" in sf.near_expiry([chain(put_wall=995)], "AAA", late)[1]
    assert len(sf.near_expiry([chain(call_wall=1011)], "AAA", late)) == 1 and len(sf.near_expiry([chain(call_wall=1010, spot=None)], "AAA", late)) == 1
    assert sf.near_expiry([chain(early, call_wall=1000)], "AAA", early) == []


def test_expiry_notes_need_recent_figures_of_the_stock_itself():
    """No contracts, another stock's contracts, figures six days old, a year without a holiday list: nothing. Five days old still speaks. In `check` the note stands beside the others."""
    today = dt.date(2026, 12, 28)
    assert sf.near_expiry([], "AAA", today) == sf.near_expiry([chain(today, symbol="BBB")], "AAA", today) == sf.near_expiry([chain(dt.date(2026, 12, 22))], "AAA", today) == []
    assert len(sf.near_expiry([chain(dt.date(2026, 12, 23))], "AAA", today)) == 1
    assert sf.near_expiry([chain(dt.date(2030, 1, 28), option_expiry="2030-01-29")], "AAA", dt.date(2030, 1, 28)) == []
    said = run([chain(today)], today=today)[0]
    assert "its futures and options expire 29 Dec" in said


def owner(kind, value=None, days=1, promoter=True, symbol="AAA", mode="Open Market"):
    """One filing or index change `days` before TODAY."""
    return {"kind": kind, "symbol": symbol, "trade_date": TODAY - dt.timedelta(days=days), "key": f"{kind}{days}{value}", "value": value, "qty": None, "detail": {"promoter": promoter, "mode": mode}}


@pytest.mark.parametrize("facts, said", [
    ([owner("holder_filing", -0.5)], "a promoter filed a sale of 0.5% of the company (21 Dec)"),
    ([owner("holder_filing", -0.49)], ""),
    ([owner("holder_filing", Decimal("-1"), 3), owner("holder_filing", -2.0, 30), owner("holder_filing", 5.0)], "a promoter filed a sale of 2.0% of the company (22 Nov)"),
    ([owner("holder_filing", -2.0, 31)], ""),
    ([owner("holder_filing", -4.23, mode="Inter-se transfer")], ""),
    ([owner("holder_filing", -2.0, mode=None)], "a promoter filed a sale of 2.0% of the company (21 Dec)"),
    ([owner("holder_filing", -2.0, promoter=False)], ""),
    ([owner("holder_filing", -2.0, symbol="BBB"), owner("index_drop", symbol="BBB")], ""),
    ([owner("holder_filing", None)], ""),
    ([owner("index_drop", days=4)], "left the NIFTY 500 (18 Dec): index funds sell"),
    ([owner("index_add", days=2), owner("index_drop", days=4)], ""),
    ([owner("index_drop"), owner("index_add")], ""),
    ([owner("index_add"), owner("index_drop")], "left the NIFTY 500 (21 Dec): index funds sell"),
    ([owner("index_drop", days=2), owner("index_add", days=4)], "left the NIFTY 500 (20 Dec): index funds sell")])
def test_owners_who_left_are_named(facts, said):
    """The largest promoter sale of 30 days, from 0.5%, never a sum; transfers between promoters, other holders and other stocks do not count; only the newest index change speaks."""
    assert "; ".join(sf.owners(facts, "AAA", TODAY)) == said
    assert run([*delivery(last=BIG), *ban_file(), *facts])[0].endswith(said)


def test_the_reader_asks_for_the_owner_rows_too():
    """Filings and index changes come with the delivery rows, for the asked stocks only."""
    assert "symbol = ANY(%s) AND (kind IN ('delivery', 'bulk_deal', 'block_deal', 'holder_filing', 'index_add', 'index_drop', 'notice')" in sf.FACTS_SQL and sf.FACTS_SQL.count("%s") == 2 and sf.FACTS_SQL.endswith("ORDER BY trade_date, observed_at")


def test_a_ranked_name_without_a_price_is_still_checked():
    """No price: no price note, and the volume history alone cannot give a turnover; the lists still speak."""
    volumes = [{"instrument_key": "NSE_EQ|INE1", "trade_date": TODAY - dt.timedelta(days=i), "max_captured_volume": 10} for i in range(6, -1, -1)]
    notes, gaps = run(volumes=volumes, entry=None, listed=lists(limit={"AAA": 91.6}))
    assert notes == "92% of the F&O limit used: ban risk" and "turnover" in gaps
    assert "turnover" not in run(volumes=volumes, entry=100.0)[1]


@pytest.mark.parametrize("when, speaks", [("2026-12-23T03:37:59", False), ("2026-12-23T03:38:00", True), ("2026-12-23T09:59:59", True), ("2026-12-23T10:00:00", False), ("2026-12-26T05:00:00", False), ("2026-12-25T05:00:00", False), ("2031-01-02T05:00:00", False)])
def test_moves_are_flagged_only_while_the_day_trades(when, speaks):
    """UTC times: 09:08 to 15:30 IST on a session day; not on a Saturday, on Christmas or in a year without a holiday list."""
    assert sf.moves_speak(dt.datetime.fromisoformat(when + "+00:00")) is speaks


@pytest.mark.parametrize("change, said", [(4.5, "+4.5% from the last close: too far to chase, look for news"), (-4.5, "-4.5% from the last close: too far to chase, look for news"), (4.49, ""), (-4.49, ""), (0.0, ""), (None, "no live price")])
def test_only_a_large_move_is_spoken_of(change, said):
    """From 4.5% either way; a smaller move is not told, a missing price is."""
    assert sf.move_note({"change_pct": change}) == said and sf.move_note(None) == "no live price"


def quarter(end, profit, symbol="AAA"):
    """One stored quarterly result."""
    seen = dt.datetime(2026, 11, 1, tzinfo=dt.timezone.utc)
    return {"symbol": symbol, "period_end": dt.date.fromisoformat(end), "basis": "consolidated", "available_at": seen, "observed_at": seen, "lines": {"revenue": 100.0, "net_profit": profit}}


def holding(end, promoter, symbol="AAA"):
    """One stored ownership table."""
    seen = dt.datetime(2026, 11, 1, tzinfo=dt.timezone.utc)
    return {"symbol": symbol, "quarter_end": dt.date.fromisoformat(end), "available_at": seen, "observed_at": seen, "holding_pct": {"promoter": promoter, "public": 100.0 - promoter}}


HELD = [holding("2026-09-30", 50.0), holding("2026-06-30", 50.0)]


@pytest.mark.parametrize("quarters, holders, notes, gaps", [
    ([quarter("2026-09-30", 60.0), quarter("2025-09-30", 100.0)], HELD, [], []),
    ([quarter("2026-09-30", 50.0), quarter("2025-09-30", 100.0)], HELD, ["profit of the quarter to Sep 2026 fell 50% on a year ago"], []),
    ([quarter("2026-09-30", -1.0), quarter("2025-09-30", 100.0)], HELD, ["made a loss in the quarter to Sep 2026"], []),
    ([quarter("2026-09-30", 50.0), quarter("2026-06-30", 500.0)], HELD, [], []),          # no year ago on file
    ([quarter("2026-09-30", 50.0)], [holding("2026-09-30", 49.0), HELD[1]], ["promoters hold 1.0 points less than a quarter before"], []),
    ([quarter("2026-09-30", 50.0)], [holding("2026-09-30", 49.1), HELD[1]], [], []),
    ([quarter("2026-09-30", 50.0)], [holding("2026-09-30", 63.1), holding("2026-06-30", 64.1)], ["promoters hold 1.0 points less than a quarter before"], []),
    ([quarter("2026-09-30", None), quarter("2025-09-30", 100.0)], HELD, [], ["last results"]),
    ([quarter("2026-09-30", 50.0)], [holding("2026-09-30", 40.0), holding("2026-03-31", 50.0)], [], []),          # the quarter before is missing
    ([quarter("2026-09-30", -5.0, "BBB")], [holding("2026-09-30", 10.0, "BBB"), holding("2026-06-30", 60.0, "BBB")], [], ["last results", "ownership"]),
    ([quarter("2026-06-05", -5.0)], [holding("2026-03-31", 40.0), holding("2025-12-31", 60.0)], [], ["ownership"]),
])
def test_the_last_quarter_speaks_up(quarters, holders, notes, gaps):
    """A loss, a profit halved on a year ago, a promoter share down by a point: said. Anything not on file or too old: not checked."""
    stored = {"quarters": quarters, "holders": holders}
    said, missing = sf.last_quarter("AAA", stored, TODAY)
    if gaps == ["ownership"]:          # a quarter that ended exactly 200 days ago still speaks, one of 201 days does not
        assert missing == ["ownership"] and said == ["made a loss in the quarter to Jun 2026"] and sf.last_quarter("AAA", stored, TODAY + dt.timedelta(days=1))[1] == ["last results", "ownership"]
    else:
        assert (said, missing) == (notes, gaps)


def test_the_last_quarter_stands_beside_the_other_notes():
    """`check` adds it when the rows were read."""
    out = sf.check({"symbol": "AAA", "key": "NSE_EQ|INE1", "entry": 100.0}, {"facts": delivery(**BIG) + ban_file(), "volumes": [], "actions": [], "lists": lists(), "quarters": [quarter("2026-09-30", -1.0)], "holders": []}, TODAY)
    assert out == {"look twice": "made a loss in the quarter to Sep 2026", "not checked": "ownership"}
