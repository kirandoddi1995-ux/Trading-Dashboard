"""The margin estimate on invented parameters in the exchange's real layouts; every rupee is worked out by hand or by a direct option price."""
import datetime as dt
import io
import json
import math
import zipfile
from contextlib import contextmanager

import pytest

import exchange_daily as ed
import option_strategy
import span_margin as sm
from iv_surface import black_scholes_price

DAY = dt.date(2026, 12, 22)
NOW = dt.datetime(2026, 12, 22, 14, 0, tzinfo=dt.timezone.utc)
STOCK, INDEX = (30.0, 10.0, 100.0), (9.0, 4.0, 100.0)
INDEX_RATES = (2.0, 3.0)


def under(name="AAA", price="200.000000", scan="18.00", vol="0.10"):
    """One underlying's block."""
    return f"<phyPf>\n<pfId>1</pfId>\n<pfCode>{name}</pfCode>\n<phy><cId>1</cId><pe>00000000</pe>\n<p>{price}</p><d>0</d><v>0</v>\n<scanRate>\n<r>1</r>\n<priceScan>{scan}</priceScan>\n<volScan>{vol}</volScan>\n</scanRate></phy>\n</phyPf>"


def span_zip(day=DAY, *extra, n=150, names=("x.spn",)):
    """The zip with `n` plain underlyings, the extra blocks and a future that must not be read."""
    text = f"<?xml version=\"1.0\"?>\n<spanFile><fileFormat>4.00</fileFormat>\n<created>{day:%Y%m%d}1739</created>\n" + "".join([*(under(f"S{i}") for i in range(n)), *extra]) + "<futPf><pfCode>FUTONLY</pfCode><p>1</p></futPf></spanFile>"
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name in names:
            z.writestr(name, text)
    return out.getvalue()


def elm_csv(day=DAY, *extra, n=150):
    """The rate file with `n` plain stocks and the extra lines."""
    return "\n".join([f"Sr No.,Symbol,Instrument Type,Normal ELM Margin%,Additional ELM% for Trade Date {day:%d-%b-%Y},Total applicable ELM%"]
                     + [f"1,S{i},{kind},{rate},0,{rate}" for i in range(n) for kind, rate in (("OTH", 3.5), ("OTM", 5.25))] + list(extra)).encode()


def test_the_scan_file_gives_each_underlying_its_range_and_price():
    """AAA: 18 on 200 is 9%, volatility 0.10 is 10 points. The future's block is not an underlying. The file writes M&amp;M, every other file M&M."""
    row, = sm.parse_scan(span_zip(DAY, under("M&amp;M")), DAY, observed_at=NOW)
    detail = json.loads(row["detail"])
    assert detail["M&M"] == [9.0, 10.0, 200.0] and "FUTONLY" not in detail and row["value"] == 151 and (row["kind"], row["symbol"], row["key"], row["trade_date"]) == ("margin", "*", "scan", DAY)


@pytest.mark.parametrize("raw, why", [(b"x", "not a zip"), (span_zip(names=("a", "b")), "not one file"), (span_zip(dt.date(2026, 12, 21)), "not made on"), (span_zip(n=149), "only 149"), (span_zip(DAY, under(scan="0.00")), "impossible figures for AAA"),
                                      (span_zip(DAY, under(scan="200.00")), "impossible"), (span_zip(DAY, under(vol="1.00")), "impossible"), (span_zip(DAY, under(price="0.00")), "impossible"), (span_zip(DAY, "<phyPf><pfCode>B</pfCode></phyPf>"), "without price")])
def test_a_wrong_scan_file_is_refused(raw, why):
    """Another day, a partial file, a zero or absurd range, a missing figure."""
    with pytest.raises(ed.FactError, match=why):
        sm.parse_scan(raw, DAY, observed_at=NOW)


def test_the_rate_file_gives_both_rates_of_each_symbol():
    """The last column, normal then far out of the money."""
    row, = sm.parse_elm(elm_csv(DAY, "9,BBB,OTH,3.5,15,18.5", "9,BBB,OTM,5.25,15,20.25"), DAY, observed_at=NOW)
    assert json.loads(row["detail"])["BBB"] == [18.5, 20.25] and row["value"] == 151 and row["key"] == "elm"


@pytest.mark.parametrize("raw, why", [(elm_csv(dt.date(2026, 12, 21)), "not for"), (elm_csv(n=149), "149 symbols"), (elm_csv(DAY, "9,BBB,OTH,3.5,0,3.5"), "without both"), (elm_csv(DAY, "9,S1,OTH,3.5,0,3.5"), "unexpected row for S1"),
                                      (elm_csv(DAY, "9,BBB,FUT,3.5,0,3.5"), "unexpected"), (elm_csv(DAY, "9,BBB,OTH,3.5,0,-"), "unexpected"), (elm_csv(DAY, "9,BBB,OTH,3.5,0,101"), "unexpected")])
def test_a_wrong_rate_file_is_refused(raw, why):
    """Another day, too few symbols, one rate only, a repeated or unknown row, no rate, over 100%."""
    with pytest.raises(ed.FactError, match=why):
        sm.parse_elm(raw, DAY, observed_at=NOW)


def need(*legs, symbol="AAA", days=1, vol=1.0, scan=STOCK, elm=(3.5, 5.25), spot=100.0, **more):
    """The estimate for (kind, side, strike, units) legs; at 1 day and 1% volatility an option is worth its pay-off, so the cases can be done by hand."""
    cleaned = option_strategy.clean([{"kind": k, "side": s, "strike": x, "premium": 1.0, "units": u} for k, s, x, u in legs])
    return {k: pytest.approx(v, abs=0.6) for k, v in sm.estimate(cleaned, symbol=symbol, spot=spot, days=days, volatility_pct=vol, scan=scan, elm=elm, **more).items()}


def test_a_future_is_margined_on_the_full_range_and_its_value():
    """NIFTY: 50 units lose 9 each at the bottom of the range; 2% of the last close on top, whatever price it was traded at. Bought or sold is the same."""
    for side in ("BUY", "SELL"):
        assert need(("FUT", side, 110.0, 50), symbol="NIFTY", scan=INDEX, elm=None) == {"span": 450.0, "extreme": 100.0, "total": 550.0}


def test_a_bought_option_needs_no_margin_beyond_its_premium():
    """Its loss is never more than what was paid."""
    assert need(("CE", "BUY", 90.0, 100)) == {"span": 0, "extreme": 0, "total": 0}
    assert need(("PE", "BUY", 100.0, 100), days=30, vol=30.0) == {"span": 0, "extreme": 0, "total": 0}


def test_a_hedge_caps_the_loss_the_exchange_counts():
    """Sold 110 call, 30% range: 20 a unit. With a bought 120 call: 10 a unit. The sold leg alone carries the 3.5%."""
    assert need(("CE", "SELL", 110.0, 100)) == {"span": 2000.0, "extreme": 350.0, "total": 2350.0}
    assert need(("CE", "SELL", 110.0, 100), ("CE", "BUY", 120.0, 100)) == {"span": 1000.0, "extreme": 350.0, "total": 1350.0}


def test_the_extreme_move_catches_a_far_option():
    """A 135 call is worthless at +30%, 25 at +60%, counted at 35%: 8.75 a unit; 35% out of the money is far, 5.25%. A put 35% below is the mirror image. Exactly 30% out is not far."""
    assert need(("CE", "SELL", 135.0, 100)) == {"span": 875.0, "extreme": 525.0, "total": 1400.0} and need(("PE", "SELL", 65.0, 100)) == {"span": 875.0, "extreme": 525.0, "total": 1400.0}
    assert need(("PE", "SELL", 70.0, 100))["extreme"] == 350.0


def test_an_index_option_is_far_at_ten_percent_and_dearer_on_expiry_day():
    """11% out: 3% instead of 2%. On the expiry day itself 2% more, not the day before; a stock has no such addition."""
    call = lambda strike, days, today=False, symbol="NIFTY": need(("CE", "SELL", strike, 100), symbol=symbol, days=days, scan=INDEX, elm=INDEX_RATES, expires_today=today)["extreme"]
    assert [call(111.0, 5), call(109.0, 5), call(109.0, 1, True), call(111.0, 1, True), call(109.0, 1), call(109.0, 1, True, "AAA")] == [300.0, 200.0, 400.0, 500.0, 200.0, 200.0]
    assert need(("CE", "SELL", 109.0, 100), symbol="NIFTY", days=5, scan=INDEX, elm=None)["extreme"] == 200.0          # the published rates stand in


def test_an_index_option_over_nine_months_away_has_its_own_rate_and_range():
    """275 days: 5% near or far and a range of at least 17.7%; at 274 days, for a stock or for a future alone, the usual figures."""
    sold = lambda days, symbol="NIFTY", strike=100.0, scan=INDEX: need(("CE", "SELL", strike, 100), symbol=symbol, days=days, vol=15.0, scan=scan, elm=INDEX_RATES)
    assert [sold(275)["extreme"], sold(275, strike=120.0)["extreme"], sold(274)["extreme"], sold(275, "AAA")["extreme"]] == [500.0, 500.0, 200.0, 200.0]
    wide = [17.7, *INDEX[1:]]
    assert sold(275) == sold(275, scan=wide) and sold(274)["span"].expected < sold(274, scan=wide)["span"].expected - 100 and sold(275, scan=[25.0, *INDEX[1:]])["span"].expected > sold(275)["span"].expected + 100
    assert need(("FUT", "BUY", 100.0, 100), symbol="NIFTY", days=275, scan=INDEX, elm=None)["span"] == 900.0
    assert need(("FUT", "BUY", 100.0, 100), ("CE", "BUY", 100.0, 5), ("CE", "SELL", 100.0, 5), symbol="NIFTY", days=275, scan=INDEX, elm=None)["span"] == 900.0          # cancelled options are no options


def test_a_sold_option_adds_what_buying_it_back_costs():
    """A sold 90 call is worth 10 now and 40 at +30%: 30 of risk and 10 to buy it back. A bought 80 call worth 20 pays for it and more."""
    assert need(("CE", "SELL", 90.0, 100)) == {"span": 4000.0, "extreme": 350.0, "total": 4350.0}
    assert need(("CE", "SELL", 90.0, 100), ("CE", "BUY", 80.0, 100))["span"] == 0


def test_strikes_of_another_underlying_are_named():
    """Half and double the close are still possible; beyond them each price is named once, a future's traded price too."""
    legs = [{"kind": "CE", "strike": k} for k in (50.0, 200.0, 49.99, 200.01, 49.99)] + [{"kind": "FUT", "strike": 1000.0}]
    assert sm.far_strikes(legs, 100.0) == [49.99, 200.01, 1000.0] and sm.far_strikes(legs[:2], 100.0) == []


def test_the_extreme_loss_margin_uses_the_last_close_not_the_typed_price():
    """Close 100, typed price 105: the 132 call is 32% away from the close, so it is far and charged on 100. So is a future."""
    assert need(("FUT", "BUY", 105.0, 100), spot=105.0)["extreme"] == 350.0
    assert need(("CE", "SELL", 132.0, 100), spot=105.0)["extreme"] == 525.0


def test_opposite_legs_of_one_contract_cancel():
    """100 sold and 60 bought of one call are 40 sold; equal sizes are nothing; futures at two prices are one contract."""
    assert need(("CE", "SELL", 110.0, 100), ("CE", "BUY", 110.0, 60)) == need(("CE", "SELL", 110.0, 40))
    assert need(("CE", "SELL", 110.0, 50), ("CE", "BUY", 110.0, 50)) == {"span": 0, "extreme": 0, "total": 0}
    assert need(("FUT", "BUY", 100.0, 30), ("FUT", "SELL", 105.0, 30)) == {"span": 0, "extreme": 0, "total": 0}
    assert need(("FUT", "BUY", 100.0, 30), ("FUT", "BUY", 120.0, 30), ("FUT", "SELL", 200.0, 20))["extreme"] == 40 * 100.0 * 0.035


def test_the_worst_case_is_priced_two_days_on_with_volatility_moved():
    """A sold at-the-money straddle with 30 days left: the largest of the cases priced one by one here, which is a full move with volatility up, not down."""
    price = lambda spot, days, vol: sum(black_scholes_price(spot, 100.0, days / 365, vol, option_type=k, risk_free_rate=math.log(1.08)) for k in ("CE", "PE"))
    cases = {(move, shift): price(100 * (1 + 0.3 * move), 28, 0.3 + shift) - price(100, 30, 0.3) for move in (0, 1 / 3, -1 / 3, 2 / 3, -2 / 3, 1, -1) for shift in (0.1, -0.1)}
    worst = max(cases, key=cases.get)
    assert abs(worst[0]) == 1 and worst[1] == 0.1
    assert need(("CE", "SELL", 100.0, 100), ("PE", "SELL", 100.0, 100), days=30, vol=30.0)["span"] == pytest.approx(100 * (cases[worst] + price(100, 30, 0.3)), abs=0.6)          # the risk and the cost of buying both back
    sold = black_scholes_price(100, 100, 30 / 365, 0.05, option_type="CE", risk_free_rate=math.log(1.08))          # volatility under the range's 10 points: floored, never negative
    assert need(("CE", "SELL", 100.0, 100), days=30, vol=5.0)["span"].expected > 100 * 30 > 100 * (30 - sold)


def test_a_bought_option_pays_towards_other_risk():
    """A bought 90 call under a sold future: up is even, down the call loses its 10 while the future gains, so SPAN is nil; the future still carries its 3.5%."""
    assert need(("CE", "BUY", 90.0, 100), ("FUT", "SELL", 100.0, 100)) == {"span": 0, "extreme": 350.0, "total": 350.0}


def test_a_stock_without_a_rate_is_refused():
    """Only an index falls back on the published rates."""
    with pytest.raises(ValueError, match="AAA"):
        need(("FUT", "BUY", 100.0, 1), elm=None)


class Repo:
    """Serves the stored rows and records the statements."""

    def __init__(self, rows):
        """`rows`: (key, day, detail)."""
        self.rows, self.log = rows, []

    def ensure_schema(self):
        """The role check."""
        self.log.append("checked")

    @contextmanager
    def connect(self):
        """Itself."""
        yield self

    def execute(self, sql, params=None):
        """Keep the call."""
        self.log.append((sql.split()[0], params))
        return self

    def fetchall(self):
        """The rows."""
        return self.rows


def test_the_page_reads_both_files_or_nothing():
    """Role check, READ ONLY, one SELECT of the last week; each file keeps its own day; one file alone is no estimate."""
    repo = Repo([("scan", DAY, {"A": 1}), ("elm", dt.date(2026, 12, 21), {"A": 2})])
    assert sm.read(repo, DAY) == {"scan": {"A": 1}, "scan_day": DAY, "elm": {"A": 2}, "elm_day": dt.date(2026, 12, 21)} and repo.log == ["checked", ("SET", None), ("SELECT", (dt.date(2026, 12, 15),))]
    assert sm.read(Repo([("scan", DAY, {})]), DAY) == {}
