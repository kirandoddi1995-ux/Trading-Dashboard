"""F&O figures from invented contracts, worked out by hand."""
import datetime as dt
import io
import math
import zipfile

import numpy as np
import pytest

import fo_chain as fc

DAY, NEAR, FAR = dt.date(2026, 12, 22), dt.date(2026, 12, 29), dt.date(2027, 1, 25)


def line(kind, name="AAA", expiry=NEAR, strike="", right="", close=0.0, prev=0.0, settle=None, spot=100.0, oi=0, change=0, day=DAY):
    """One file row."""
    return {"TradDt": day.isoformat(), "FinInstrmTp": kind, "TckrSymb": name, "FininstrmActlXpryDt": expiry.isoformat() if isinstance(expiry, dt.date) else expiry, "StrkPric": strike, "OptnTp": right,
            "ClsPric": close, "PrvsClsgPric": prev, "UndrlygPric": spot, "SttlmPric": close if settle is None else settle, "OpnIntrst": oi, "ChngInOpnIntrst": change, "Other": "x"}


def pack(rows, names=("f.csv",), columns=None):
    """The rows as NSE's zip."""
    columns = columns or list(line("STF"))
    text = ",".join(columns) + "\n" + "".join(",".join(str(r[c]) for c in columns) + "\n" for r in rows)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        for n in names:
            z.writestr(n, text)
    return buffer.getvalue()


def future(**kw):
    """A stock future."""
    return line("STF", **{"close": 101.0, "prev": 100.0, "oi": 800, "change": 50, **kw})


def option(strike, right, oi, **kw):
    """A stock option."""
    return line("STO", strike=strike, right=right, oi=oi, **kw)


def test_futures_basis_rollover_and_build_up():
    """Near 101 against an index of 100 is 1%; 200 of 1,000 contracts in the later month is 20%; price up with open interest up (+50 +20) is a long build-up."""
    f = fc.facts(pack([line("IDF", close=101.0, prev=100.0, oi=800, change=50), line("IDF", expiry=FAR, close=102.0, oi=200, change=20)]), DAY)["AAA"]
    assert (f["basis_pct"], f["rollover_pct"], f["future_oi"], f["buildup"], f["future_oi_change"], f["spot"]) == (1.0, 20.0, 1000.0, "long build-up", 70.0, 100.0)
    assert f["future_expiry"] == "2026-12-29" and "pcr" not in f


def test_a_stock_that_closes_by_auction_gets_no_basis_from_the_file():
    """The auction's price and the future's close are of different moments since 3 August 2026; the day before they were not."""
    day, eve = fc.AUCTION_FROM, fc.AUCTION_FROM - dt.timedelta(days=3)
    assert "basis_pct" not in fc.facts(pack([future(day=day)]), day)["AAA"] and fc.facts(pack([future(day=eve)]), eve)["AAA"]["basis_pct"] == 1.0


@pytest.mark.parametrize("close,change,word", [(99.0, 5, "short build-up"), (101.0, -5, "short covering"), (99.0, -5, "long unwinding"), (100.0, 5, None), (101.0, 0, None)])
def test_the_other_build_up_words(close, change, word):
    """Price against open interest; an unchanged price or open interest gets no word."""
    assert fc.facts(pack([future(close=close, change=change)]), DAY)["AAA"].get("buildup") == word


def test_a_contract_expiring_today_is_out_of_every_figure():
    """Today's expiry held 9,000; only the live month counts, so nothing is rolled over yet."""
    f = fc.facts(pack([future(expiry=DAY, oi=9000), future(expiry=FAR, oi=100), option(100, "CE", 9000, expiry=DAY), option(100, "CE", 10, expiry=FAR), option(100, "PE", 5, expiry=FAR)]), DAY)["AAA"]
    assert f["future_oi"] == 100 and f["rollover_pct"] == 0.0 and f["call_oi"] == 10 and f["option_expiry"] == "2027-01-25"


def test_put_call_ratio_walls_and_max_pain():
    """Calls 10 at 90, 50 at 100, 20 at 110; puts 40, 30, 5. Ratio 75/80. Value of all options at 90: puts 30x10 + 5x20 = 400; at 100: calls 10x10 + puts 5x10 = 150; at 110: calls 10x20 + 50x10 = 700. Least at 100.
    The next month is left out."""
    rows = [option(k, r, oi) for k, c, p in ((90, 10, 40), (100, 50, 30), (110, 20, 5)) for r, oi in (("CE", c), ("PE", p))] + [option(100, "CE", 99999, expiry=FAR)]
    f = fc.facts(pack(rows), DAY)["AAA"]
    assert (f["pcr"], f["call_wall"], f["put_wall"], f["max_pain"], f["call_oi"], f["put_oi"]) == (0.938, 100.0, 90.0, 100.0, 80.0, 75.0)


def priced(vol, forward=100.0, days=7, strikes=(95, 100, 105), oi=1_000_000, **kw):
    """Options priced at one volatility, so the reading must give it back."""
    k = np.array(strikes, dtype=float)
    out = []
    for right in ("CE", "PE"):
        price = fc._black(forward, k, days / 365, np.full(len(k), vol), np.full(len(k), right == "CE"))
        out += [option(s, right, oi if right == "CE" else kw.get("put_oi", oi), settle=round(float(p), 6)) for s, p in zip(strikes, price)]
    return out


def test_at_the_money_volatility_is_recovered_and_uses_the_future_as_forward():
    """Options priced at 25% on a forward of 103 while the spot is 100: with the future at 103 the nearest strike is 105 and 25% comes back; a price no volatility can explain leaves the figure out."""
    rows = priced(0.25, forward=103.0)
    f = fc.facts(pack([future(close=103.0), *rows]), DAY)["AAA"]
    assert f["atm_iv"] == pytest.approx(25.0, abs=0.02)
    for r in rows:
        if r["StrkPric"] == 105 and r["OptnTp"] == "CE":
            r["SttlmPric"] = 0.0
    assert "atm_iv" not in fc.facts(pack([future(close=103.0), *rows]), DAY)["AAA"]


def test_option_prices_agree_with_the_projects_own_formula():
    """Black on the forward equals `iv_surface`'s Black-Scholes on the spot, calls and puts alike (30 days, 22%)."""
    from iv_surface import black_scholes_price
    years, spot = 30 / 365, 100.0
    k = np.array([90.0, 100.0, 115.0])
    for right in ("CE", "PE"):
        mine = fc._black(spot * math.exp(fc.RATE * years), k, years, np.full(3, 0.22), np.full(3, right == "CE"))
        assert mine == pytest.approx([black_scholes_price(spot, s, years, 0.22, option_type=right, risk_free_rate=fc.RATE) for s in k], abs=1e-9)


def test_the_forward_is_the_future_of_the_options_own_month():
    """Options live only in the far month, priced off that month's future at 110; the near future at 101 must not be used."""
    rows = [{**r, "FininstrmActlXpryDt": FAR.isoformat()} for r in priced(0.25, forward=110.0, days=34, strikes=(105, 110, 115))]
    f = fc.facts(pack([future(), future(expiry=FAR, close=110.0), *rows]), DAY)["AAA"]
    assert f["atm_iv"] == pytest.approx(25.0, abs=0.02)


def test_a_placeholder_option_without_a_strike_does_not_choose_the_month():
    """A zero-strike line in the near month beside real options in the far month: the far month's future (110) is still the forward."""
    rows = [{**r, "FininstrmActlXpryDt": FAR.isoformat()} for r in priced(0.25, forward=110.0, days=34, strikes=(105, 110, 115))]
    f = fc.facts(pack([future(), future(expiry=FAR, close=110.0), option(0, "CE", 5), *rows]), DAY)["AAA"]
    assert f["atm_iv"] == pytest.approx(25.0, abs=0.02) and f["option_expiry"] == FAR.isoformat()


def test_the_gamma_estimate_matches_the_formula_and_flips_with_the_heavier_side():
    """One strike at the forward (100), 7 days, 20%: gamma = pdf(d1) / (S vol root t). A million calls against 400,000 puts: 600,000 x gamma x 100 squared x 1% / 1 crore. Puts heavier: negative."""
    years = 7 / 365
    root = 0.20 * math.sqrt(years)
    gamma = math.exp(-(root / 2) ** 2 / 2) / math.sqrt(2 * math.pi) / (100 * root)
    f = fc.facts(pack([future(close=100.0), *priced(0.20, strikes=(100,), put_oi=400_000)]), DAY)["AAA"]
    assert f["gamma_crore"] == round(600_000 * gamma * 100 ** 2 * 0.01 / 1e7, 2) and f["gamma_crore"] > 0
    assert fc.facts(pack([future(close=100.0), *priced(0.20, strikes=(100,), oi=400_000, put_oi=1_000_000)]), DAY)["AAA"]["gamma_crore"] == -f["gamma_crore"]


def test_gamma_is_left_out_when_too_much_open_interest_cannot_be_priced():
    """Unpriceable options hold 25% of the open interest: no estimate. At 10% it is given."""
    base = [future(close=100.0), *priced(0.20, strikes=(100,), oi=450, put_oi=450)]
    assert "gamma_crore" in fc.facts(pack([*base, option(120, "CE", 100)]), DAY)["AAA"] and "gamma_crore" not in fc.facts(pack([*base, option(120, "CE", 300)]), DAY)["AAA"]


def test_without_a_future_the_spot_is_grown_at_the_fixed_rate():
    """Forward = 100 x e^(6% x 7/365): options priced off it give their volatility back."""
    forward = 100 * math.exp(0.06 * 7 / 365)
    assert fc.facts(pack(priced(0.30, forward=forward)), DAY)["AAA"]["atm_iv"] == pytest.approx(30.0, abs=0.02)


def test_missing_parts_are_left_out_never_zero():
    """No open interest: no ratio, walls or max pain. No spot: no basis, volatility or gamma. Only calls: a ratio of 0 is real, no put strike."""
    f = fc.facts(pack([option(100, "CE", 0), option(100, "PE", 0)]), DAY)["AAA"]
    assert not {"pcr", "call_wall", "put_wall", "max_pain", "gamma_crore"} & set(f)
    f = fc.facts(pack([future(spot=0.0), option(100, "CE", 5, spot=0.0)]), DAY)["AAA"]
    assert not {"spot", "basis_pct", "atm_iv", "gamma_crore", "put_wall"} & set(f) and f["pcr"] == 0.0


def test_a_wrong_file_is_refused():
    """Another day, a missing column, a bad number, a negative price, a bad expiry, an unknown type or option side, two files, no zip, nothing alive."""
    for raw, why in ((pack([future(day=dt.date(2026, 12, 21))]), "row dated"), (pack([future()], columns=[c for c in line("STF") if c != "OpnIntrst"]), "missing"), (pack([future(close="x")]), "unreadable figure"),
                     (pack([future(close=-1.0)]), "impossible"), (pack([future(oi="nan")]), "impossible"), (pack([future(oi=-1)]), "impossible"), (pack([future(expiry="soon")]), "unreadable expiry"), (pack([line("XXX")]), "unknown instrument"),
                     (pack([option(100, "XX", 1)]), "option type"), (pack([future()], names=("a.csv", "b.csv")), "exactly one"), (b"nope", "unreadable zip"), (pack([future(expiry=DAY)]), "no live")):
        with pytest.raises(fc.ChainError, match=why):
            fc.facts(raw, DAY)
    order = [c for c in line("STF") if c != "OpnIntrst"] + ["OpnIntrst"]
    whole, blank = pack([future()], columns=order), pack([future(oi="", change="")])
    text = zipfile.ZipFile(io.BytesIO(whole)).read("f.csv").decode()
    cut = io.BytesIO()
    with zipfile.ZipFile(cut, "w") as z:
        z.writestr("f.csv", text.rstrip("\n").rsplit(",", 1)[0])
    with pytest.raises(fc.ChainError, match="line 2: the record is cut short"):
        fc.facts(cut.getvalue(), DAY)
    assert fc.facts(blank, DAY)["AAA"]["future_oi"] == 0          # a blank cell is NSE's way of writing nothing
    assert fc.facts(pack([future(change=-5)]), DAY)["AAA"]["future_oi_change"] == -5.0


def test_the_address_names_the_day():
    """The date is in the file name."""
    assert fc.url(DAY).endswith("BhavCopy_NSE_FO_0_0_0_20261222_F_0000.csv.zip")
