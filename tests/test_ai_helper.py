"""The helper: what it understands by itself, what goes to Google (and what never does), what is thrown out of an answer, each card on invented data, and the page."""
import ast
import datetime as dt
import json
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

import ai_cards as cards
import ai_helper as h
import nse_industry
import trade_cost

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "pages" / "AI_Helper.py"
NAMES = {s: r["name"] for s, r in nse_industry.members().items()}
NOW = dt.datetime(2026, 12, 29, 11, 0, tzinfo=cards.IST)


def reply(say="It shows the usual moves.", chosen=(), status=200, raw=None):
    """An answer as Google sends it."""
    text = raw if raw is not None else json.dumps({"say": say, "cards": list(chosen)})
    return SimpleNamespace(status_code=status, json=lambda: {"candidates": [{"content": {"parts": [{"text": "thinking", "thought": True}, {"text": text}]}}]})


class Google:
    """Keeps every request and answers in turn; an exception in the list is raised."""

    def __init__(self, *answers):
        """The last answer is repeated."""
        self.answers, self.sent = list(answers), []

    def post(self, url, *, headers, json, timeout):
        """One request."""
        self.sent.append((url, headers, json))
        got = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(got, Exception):
            raise got
        return got


@pytest.mark.parametrize("question,stock,first", [
    ("Why is Reliance on the list?", "RELIANCE", "lists"), ("how many shares of INFY can i buy with ₹10,000 at risk", "INFY", "size"), ("check my plan TCS buy at 3000 stop 2900 target 3300", "TCS", "check"),
    ("hdfc bank news", "HDFCBANK", "news"), ("tell me about Titan", "TITAN", "price"), ("state bank of india", "SBIN", "price"), ("what did the promoters of itc do", "ITC", "owners"), ("how far does wipro move", "WIPRO", "range"),
    ("why did i buy lupin", "LUPIN", "note"), ("is cipla safe", "CIPLA", "careful"), ("what has passed its test", None, "proven"), ("which stocks go up tomorrow", None, "weak"), ("what matters today", None, "today"),
    ("where can i find mutual funds", None, "page"), ("until when is it counted", None, "counting"), ("good morning", None, None), ("i want to plan for the future", None, None)])
def test_a_question_is_understood_without_any_ai(question, stock, first):
    """The stock by symbol or name, and the card that answers."""
    found = h.route(question, NAMES)
    assert h.find_stock(question, NAMES) == stock and (found[0]["card"] if found else None) == first and all(c.get("stock") == stock for c in found if c["card"] in h.STOCK_CARDS)


def test_several_companies_or_none():
    """Tata Motors is two companies: ask. "and its news" is about the one before; without one there is no card."""
    assert h.meant("is tata motors safe", NAMES) == ["TMCV", "TMPV"] and h.find_stock("is tata motors safe", NAMES) is None and len(h.meant("hdfc", NAMES)) > 1
    assert h.meant("RELIANCE or TCS?", NAMES) == ["RELIANCE", "TCS"] and h.meant("RELIANCE or TCS? (TCS)", NAMES) == ["TCS"]
    assert h.route("and its news?", NAMES, "SBIN")[0] == {"card": "news", "stock": "SBIN"} and h.route("and its news?", NAMES) == []


def test_figures_are_read_as_people_type_them():
    """Commas, k, lakh; each after its own word."""
    assert h.numbers("10,000 or 10k or 1.5 lakh, 2 crore") >= {10_000.0, 150_000.0, 2e7}
    assert h.route("how many TCS, buy at 3,000 stop loss 2,900 target 3300 risk 10k", NAMES)[0] | {} == {"card": "size", "stock": "TCS", "entry": 3000.0, "stop": 2900.0, "target": 3300.0, "risk": 10_000.0}
    assert h.route("buy TCS at ₹3,000, stop: 2,900, how many", NAMES)[0] == {"card": "size", "stock": "TCS", "entry": 3000.0, "stop": 2900.0}
    assert h.route("how many shares, entry 100 stop 95", NAMES) == [{"card": "size", "entry": 100.0, "stop": 95.0}] and h.route("how many shares", NAMES) == []          # a plan can do without a stock, not without its figures
    assert "how much worse than planned" in h.explain("what does slippage mean?") and h.explain("hello") == ""


def test_what_is_sent_holds_the_question_the_talk_and_the_guide_and_nothing_else():
    """The whole request, piece by piece. The key stands in the header only."""
    google = Google(reply())
    h.ask("KEY", "what does RSI mean?", NAMES, [("old?", "old words")] * 5, "INFY", session=google)
    url, headers, body = google.sent[0]
    assert "KEY" not in url and "KEY" not in json.dumps(body) and headers == {"x-goog-api-key": "KEY"}
    assert body["system_instruction"]["parts"] == [{"text": h.WORDS + "\n\n" + h.guide()}] and set(body) == {"system_instruction", "contents", "generationConfig"}
    assert [t["parts"][0]["text"] for t in body["contents"]] == ["old?", json.dumps({"say": "old words", "cards": []})] * h.TURNS + ["what does RSI mean?"]
    assert "INFY" not in json.dumps(body["contents"])


def test_the_news_readers_models_are_left_alone():
    """Its free limit is counted by model: the helper never asks one of them."""
    google = Google(reply(status=429))
    with pytest.raises(h.Unanswered, match="free limit"):
        h.ask("K", "x", NAMES, session=google)
    asked = [url for url, _, _ in google.sent]
    assert len(asked) == len(h.MODELS) and not any(m in url.split("/") or f"/{m}:" in url for m in h.NEWS_MODELS for url in asked)


@pytest.mark.parametrize("bad,why", [(reply(status=503), "busy"), (reply(status=401), "refused the key"), (reply(status=418), "code 418"), (reply(raw="no json"), "could not be read"), (reply(raw="[1]"), "could not be read"), (OSError("https://secret"), r"\(OSError\)$")])
def test_a_failure_is_one_plain_reason(bad, why):
    """Every model fails: the reason, no address. One that answers after a failure is enough."""
    with pytest.raises(h.Unanswered, match=why) as told:
        h.ask("K", "x", NAMES, session=Google(bad))
    assert "http" not in str(told.value)
    assert h.ask("K", "x", NAMES, session=Google(bad, reply())) == ("It shows the usual moves.", [])
    with pytest.raises(h.Unanswered, match="not on this server"):
        h.ask("", "x", NAMES)


def test_the_wait_has_an_end(monkeypatch):
    """The first model took too long: no further one is tried."""
    clock = iter((0.0, 1.0, 40.0, 80.0))
    monkeypatch.setattr(h.time, "monotonic", lambda: next(clock))
    google = Google(reply(status=503))
    with pytest.raises(h.Unanswered):
        h.ask("K", "x", NAMES, session=google)
    assert len(google.sent) == 1


def test_a_slow_model_gets_the_next_one_beside_it(monkeypatch):
    """The first is still thinking: the second is asked too and its answer is taken; nobody waits for the first. When all are slow the wait ends with a reason."""
    import threading
    hold = threading.Event()

    class Slow(Google):
        """Models of `slow` answer only when the test is over."""

        slow = frozenset(h.MODELS[:1])

        def post(self, url, *, headers, json, timeout):
            """One request."""
            got = super().post(url, headers=headers, json=json, timeout=timeout)
            if any(f"/{m}:" in url for m in self.slow):
                hold.wait(20)
            return got
    monkeypatch.setattr(h, "NEXT", 0.05)
    google, start = Slow(reply()), h.time.monotonic()
    try:
        assert h.ask("K", "x", NAMES, session=google) == ("It shows the usual moves.", []) and len(google.sent) == 2
        monkeypatch.setattr(h, "WAIT", 0.3)
        google.slow = set(h.MODELS)
        with pytest.raises(h.Unanswered, match="took too long"):
            h.ask("K", "x", NAMES, session=google)
        assert h.time.monotonic() - start < 5
    finally:
        hold.set()


@pytest.mark.parametrize("question,said,unsaid", [
    ("Is the market good for buying TCS today?", "Nobody here knows", "Stop:"), ("will infy go up tomorrow", "Nobody here knows", "Stop:"), ("what does break even mean?", "paid all the charges", "Nobody"), ("PCR?", "open puts against", "Nobody"),
    ("explain stop loss and risk reward", "Reward to risk:", "Nobody"), ("check my plan TCS buy at 3000 stop 2900 target 3300", "", "Stop:"), ("how many shares can i buy", "", "Nobody"), ("tell me about INFY", "", "Nobody")])
def test_the_apps_own_words(question, said, unsaid):
    """A question for a rise gets the plain truth, a question for a word its meaning, anything else no words."""
    got = h.explain(question)
    assert (said in got if said else got == "") and unsaid not in got


def test_figures_links_and_tips_are_taken_out_of_the_words():
    """An invented price or percentage, a call to buy, a picture: gone. A figure of the question or of the guide stays."""
    said = "It trades at ₹1,234 now. The price is 2540. It rose 3%. You should buy it. Buy at once. I recommend this. ![x](https://a.b/c?d=1) The range held 80% of the time. You can buy fewer shares with ₹10,000 at risk. RSI looks at 14 days. It has three parts."
    assert h.clean(said, h.numbers("risk 10,000")) == "!x( The range held 80% of the time. You can buy fewer shares with ₹10,000 at risk. RSI looks at 14 days. It has three parts."
    assert h.clean("Please buy RELIANCE now. Selling TCS is your choice.", set()) == "Selling TCS is your choice."
    assert "<" not in h.clean("<b>bold</b> [a](b)", set()) and len(h.clean("word " * 900, set())) <= h.SAY


def test_only_cards_and_stocks_that_exist_and_figures_that_were_typed():
    """An unknown card or page, an unknown stock without one before, a stop nobody typed: left out."""
    chosen = [{"card": "size", "stock": "tcs", "entry": 3000, "stop": 2750, "risk": 10000, "kind": "delivery"}, {"card": "size", "stock": "tcs", "entry": 3000, "stop": 2750, "risk": 10000, "kind": "delivery"}, {"card": "tips"}, {"card": "news", "stock": "NOPE"}, {"card": "page", "page": "x.py"}, "x"]
    raw = json.dumps({"say": "Here.", "cards": chosen})
    words, got = h.parse(raw, "TCS at 3000 with 10k at risk", NAMES)
    assert words == "Here." and got == [{"card": "size", "stock": "TCS", "entry": 3000.0, "risk": 10000.0, "kind": "delivery"}, {"card": "page", "page": h._page_for("TCS at 3000 with 10k at risk")}]
    assert h.parse(raw, "x", NAMES, "INFY")[1][1] == {"card": "news", "stock": "INFY"} and h.parse('{"say": 5, "cards": {}}', "x", NAMES) == ("5", [])
    plan = json.dumps({"say": "", "cards": [{"card": "check", "entry": 100, "stop": 95}]})
    assert h.parse(plan, "entry 100 stop 95", NAMES)[1] == [{"card": "check", "entry": 100.0, "stop": 95.0}] and h.parse(plan, "entry 100", NAMES)[1] == []


def test_typed_figures_keep_their_places_and_the_stock_stays():
    """Seen live on 28 December: the AI put the figures of a plan in each other's places. The word before a figure decides. A pick without the stock of the question is not taken."""
    asked = "I bought INFY at 1500, stop 1450, target 1650, is this plan ok?"
    wrong = json.dumps({"say": "Use the check card to see it. The plan is below.", "cards": [{"card": "check", "stock": "INFY", "entry": 1500, "stop": 1650, "target": 1450, "risk": 1450}]})
    right = [{"card": "check", "stock": "INFY", "entry": 1500.0, "stop": 1450.0, "target": 1650.0}]
    assert h.parse(wrong, asked, NAMES) == ("The plan is below.", right) and h.route(asked, NAMES) == right
    general, about = [{"card": "weak"}, {"card": "proven"}], [{"card": "price", "stock": "TCS"}, {"card": "range", "stock": "TCS"}]
    assert h.choose(about, general) == about and h.choose(general, about) == about and h.choose(about, []) == about and h.choose([], general) == general and h.choose(about, about[:1] + general) == about[:1] + general


@pytest.mark.parametrize("question,title", [("where do I see my practice trades", "My practice trades"), ("where can i find mutual funds", "Mutual funds"), ("where is the gold price", "Options, futures, screener"), ("where can I change my settings", "Options, futures, screener"),
                                            ("where are the charts", "Charts"), ("where do i write my notes", "Companies and my notes"), ("which page is for the momentum list", "Momentum list"), ("where am i", "Home")])
def test_the_right_page_is_found(question, title):
    """By the name in the menu first, then by what stands on it."""
    assert h.title_of(h._page_for(question)) == title


@pytest.mark.parametrize("question,card,more", [
    ("compare infosys and tcs", "compare", {"stocks": ["INFY", "TCS"]}), ("INFY, TCS or WIPRO?", "compare", {"stocks": ["INFY", "TCS", "WIPRO"]}), ("which is better, itc or lupin", "compare", {"stocks": ["ITC", "LUPIN"]}),
    ("how is the market", "market", {}), ("why is NIFTY down", "market", {}), ("IT companies with ROE above 20 and low debt", "screen", {"industry": "Information Technology"}), ("SHOW ME COMPANIES WITH LOW DEBT", "screen", {"industry": None})])
def test_the_market_a_search_and_a_comparison_are_understood(question, card, more):
    """Without any AI."""
    got = h.route(question, NAMES)[0]
    assert got["card"] == card and more.items() <= got.items()


@pytest.mark.parametrize("question,card,where", [("sbi or pnb, which is better", "compare", ["SBIN", "PNB"]), ("news of l&t", "news", "LT"), ("how far does airtel move", "range", "BHARTIARTL"), ("price of gold", "page", "app.py"), ("a new ipo", "page", "pages/ETF_IPO_Currency.py")])
def test_what_people_call_things(question, card, where):
    """Nicknames of companies, and things that have their own page."""
    got = h.route(question, NAMES)[0]
    assert got["card"] == card and where in (got.get("stocks"), got.get("stock"), got.get("page"))


@pytest.mark.parametrize("question,wanted", [
    ("option chain of reliance", "price RELIANCE,range RELIANCE,careful RELIANCE,lists RELIANCE,page app.py"), ("what is the expiry of nifty", "dates"), ("when is result of infosys", "dates INFY"), ("is market open today", "dates,today"), ("holiday list", "dates"),
    ("how much brokerage will i pay for 100 shares of TCS", "cost TCS 100"), ("charges to buy 50 infy", "cost INFY 50"), ("is HDFCBANK in ban", "careful HDFCBANK"), ("which stocks are in f&o ban", "ban"), ("what is delivery percentage of ITC", "busy ITC"),
    ("why reliance is falling", "news RELIANCE,ai RELIANCE,price RELIANCE"), ("why is the market down", "market"), ("what did AI say about INFY", "ai INFY"), ("is my stop loss correct for INFY entry 1500 stop 1480", "check INFY"),
    ("show swing stocks", "page pages/Swing_Radar.py"), ("top gainers", "page pages/Market_Home.py"), ("top 3 gainers", "page pages/Market_Home.py"), ("top 10 losers", "page pages/Market_Home.py"), ("top 3 stocks for today", "page pages/Top_Three.py,today,weak,proven"), ("what are the top three", "page pages/Top_Three.py"), ("what is moving now", "page pages/Market_Home.py"), ("set an alert", "page pages/Price_Alerts.py"), ("alert me when TCS reaches 4000", "page pages/Price_Alerts.py,touch TCS"), ("message on my phone when ITC is at 400", "page pages/Price_Alerts.py"),
    ("tell me when INFY results are due", "dates INFY"), ("tell me when reliance falls to 1200", "page pages/Price_Alerts.py,touch RELIANCE"), ("notify me if sbi goes above 900", "page pages/Price_Alerts.py"), ("one lot of reliance", "price RELIANCE,range RELIANCE,careful RELIANCE,lists RELIANCE,page app.py"), ("fii dii data", "page pages/Market_Home.py"), ("IPO list", "page pages/ETF_IPO_Currency.py"), ("how much can I lose", "page pages/Risk_Management.py"), ("data patterns", "price DATAPATTNS,range DATAPATTNS,careful DATAPATTNS,lists DATAPATTNS")])
def test_everyday_questions(question, wanted):
    """What people really ask, without any AI: the cards in their order."""
    short = lambda c: " ".join(str(x) for x in (c["card"], c.get("stock"), c.get("page"), int(c["units"]) if "units" in c else None) if x is not None)
    assert ",".join(short(c) for c in h.route(question, NAMES)) == wanted


def test_shares_are_counted_as_typed_and_a_price_is_no_number_of_shares():
    """Also with k and lakh; half a share stays half, for the card to refuse; the AI cannot add a number; a follow-up keeps its stock."""
    assert [h._units(x) for x in ("1k shares", "1.5 lakh shares", "2.5 shares", "10,000 shares of itc", "buy sbin at 750", "charges for 3 days")] == [1000.0, 150_000.0, 2.5, 10_000.0, None, None]
    raw = json.dumps({"say": "", "cards": [{"card": "cost", "stock": "SBIN", "units": 750}]})
    assert h.parse(raw, "what are the charges to buy SBIN at 750", NAMES)[1] == [{"card": "cost", "stock": "SBIN"}]
    assert h.route("and its results date?", NAMES, "INFY")[0] == {"card": "dates", "stock": "INFY"} and h.route("is the market open", NAMES, "INFY") == [{"card": "dates"}] and h.route("what are the charges for 10 shares", NAMES, "INFY") == [{"card": "cost", "stock": "INFY", "units": 10.0}]
    assert [c["card"] for c in h.route("INFY price and ban", NAMES)] == ["careful", "price"] and [c["card"] for c in h.route("INFY news and ban", NAMES)] == ["careful", "news", "ai"]


def test_the_dates_card(monkeypatch):
    """Open, closed, before and after; holidays and expiry from the reviewed calendars; results and ex-dates of one stock or the next ones."""
    lists = [{"kind": "results_date", "detail": {"INFY": ["2027-01-13", "2026-10-15"], "TCS": ["2027-01-08"], "NOBODY": ["2026-12-30"]}}, {"kind": "ex_date", "detail": {"INFY": [["2027-01-02", "Bonus 1:1"], ["2026-12-01", "Old"]]}}]
    at = desk(monkeypatch, rows=lists)
    said = words(cards.make({"card": "dates"}, at))
    assert "The market is open" in said and "next session after today is Wed 30 Dec" in said and "Tue 26 Jan 2027" in said and "NIFTY expires next on Tue 29 Dec; futures and options of stocks on Tue 29 Dec" in said
    table = cards.make({"card": "dates"}, at).table
    assert table["stock"].tolist() == ["TCS", "INFY"]
    for moment, wanted in ((dt.datetime(2026, 12, 29, 8, 0), "opens today at 9:15"), (dt.datetime(2026, 12, 29, 15, 30), "has closed for today"), (dt.datetime(2026, 12, 27, 12, 0), "closed today"), (dt.datetime(2026, 12, 25, 12, 0), "closed today")):
        at.now = moment.replace(tzinfo=cards.IST)
        assert wanted in words(cards.make({"card": "dates"}, at))
    at.now = dt.datetime(2026, 12, 29, 16, 0, tzinfo=cards.IST)
    assert "NIFTY expires next on Tue 05 Jan" in words(cards.make({"card": "dates"}, at))          # that day's expiry is over
    at.now = dt.datetime(2027, 10, 28, 12, 0, tzinfo=cards.IST)
    assert "next session after today is Fri 29 Oct, with special hours" in words(cards.make({"card": "dates"}, at))
    at.now = dt.datetime(2027, 12, 31, 12, 0, tzinfo=cards.IST)
    assert "The market is open" in words(cards.make({"card": "dates"}, at)) and "next year is not loaded" in words(cards.make({"card": "dates"}, at))
    at.now = NOW
    down = desk(monkeypatch)
    monkeypatch.setattr(cards, "_rows", lambda *a: 1 / 0)
    assert "The market is open" in words(cards.make({"card": "dates"}, down)) and "could not be read just now" in words(cards.make({"card": "dates"}, down))
    monkeypatch.setattr(cards, "_rows", lambda *a: lists)
    said = words(cards.make({"card": "dates", "stock": "INFY"}, at))
    assert "Wed 13 Jan 2027" in said and "02 Jan: Bonus 1:1" in said and "Old" not in said
    assert "No results date is on file" in words(cards.make({"card": "dates", "stock": "ITC"}, at)) and "could not be read" in words(cards.make({"card": "dates", "stock": "ITC"}, desk(monkeypatch)))


def test_the_cost_ban_and_trading_cards(monkeypatch):
    """Charges without slippage for the typed number of shares; the newest ban list; the last day against the days before."""
    at = desk(monkeypatch)
    card = cards.make({"card": "cost", "stock": "INFY", "units": 100.0}, at)
    paid = trade_cost.round_trip("Same day (intraday)", 1500.0, 1500.0, 100, 0.0)
    assert "100 shares at ₹1,500.00" in words(card) and card.table["all, ₹"][1] == pytest.approx(paid["all"] - paid["slippage"], abs=0.01) and card.table["all, ₹"][0] > card.table["all, ₹"][1]
    assert "about one lakh" in words(cards.make({"card": "cost", "stock": "INFY"}, at)) and "Name a stock" in words(cards.make({"card": "cost"}, at)) and all("whole number" in words(cards.make({"card": "cost", "stock": "INFY", "units": u}, at)) for u in (0.5, 2.7, 0.0))
    day = dt.date(2026, 12, 28)
    at = desk(monkeypatch, rows=[{"kind": "fo_ban_file", "symbol": "*", "trade_date": day}, {"kind": "fo_ban", "symbol": "KAYNES", "trade_date": day}])
    assert "List of Mon 28 Dec: **KAYNES**" in words(cards.make({"card": "ban"}, at)) and "No ban list" in words(cards.make({"card": "ban"}, desk(monkeypatch)))
    assert "nobody is banned" in words(cards.make({"card": "ban"}, desk(monkeypatch, rows=[{"kind": "fo_ban_file", "symbol": "*", "trade_date": day}])))
    rows = [{"trade_date": day - dt.timedelta(days=n), "delivered": 60.0 if n == 0 else 40.0, "lacs": 30_000.0 if n == 0 else 10_000.0} for n in range(12)]
    said = words(cards.make({"card": "busy", "stock": "INFY"}, desk(monkeypatch, rows=rows)))
    assert "**3.0 times**" in said and "₹300 crore" in said and "**60%**" in said and "usually 40%" in said and "Too few stored days" in words(cards.make({"card": "busy", "stock": "INFY"}, desk(monkeypatch, rows=rows[:5])))


@pytest.mark.parametrize("question,move", [
    ("how likely is reliance to fall 5% this week", {"percent": -5.0}), ("chance that INFY rises 3 percent", {"percent": 3.0}), ("will tcs touch 2600", {"level": 2600.0}), ("can itc reach ₹450", {"level": 450.0}), ("probability of 4% move in infy", {"percent": 4.0, "both": 1.0}), ("how likely is it that infy will fall 5% or rise 5%", {"percent": 5.0, "both": 1.0}), ("chance of -3% in tcs", {"percent": -3.0})])
def test_a_question_for_a_chance(question, move):
    """A percent with or without a direction, or a price; the AI's figures are not used."""
    got = h.route(question, NAMES)[0]
    assert got["card"] == "touch" and move.items() <= got.items() and len(got) == 2 + len(move)
    raw = json.dumps({"say": "", "cards": [{"card": "touch", "stock": got["stock"]}]})
    assert h.parse(raw, question, NAMES)[1] == [got] and h.parse(raw, "tell me about it", NAMES)[1] == []


def test_the_chance_card(monkeypatch):
    """Both ways without a direction; a price of another world is refused; no range, no answer."""
    at = desk(monkeypatch)
    card = cards.make({"card": "touch", "stock": "INFY", "percent": 4.0, "both": 1.0}, at)
    assert card.table["that is"].tolist() == ["-4.0%", "+4.0%"] and all("in 100" in x for x in card.table["touched within one week"]) and "not which way" in words(card)
    begin = RANGE["price"]
    assert cards.make({"card": "touch", "stock": "INFY", "level": round(begin * 1.05, 2)}, at).table["that is"].tolist() == ["+5.0%"] and "too far" in words(cards.make({"card": "touch", "stock": "INFY", "level": begin * 5}, at))
    assert "No range is stored" in words(cards.make({"card": "touch", "stock": "INFY", "percent": 4.0}, desk(monkeypatch, found=None)))


def test_one_stock_with_a_word_beside_it_is_no_comparison():
    """"ITC and its news" is about ITC; Tata Motors fits two and is asked back; words in capitals are no symbols in a shouted sentence."""
    assert h.several("itc and its news", NAMES) == [] and h.several("tata motors or itc", NAMES) == [] and h.several("price of itc", NAMES) == []
    shouted = {**NAMES, "IDEA": "Vodafone Idea Ltd."}
    assert h.meant("GIVE ME AN IDEA PLEASE", shouted) == [] and h.meant("NEWS OF ITC PLEASE", shouted) == ["ITC"] and h.meant("NEWS OF LT", shouted) == ["LT"] and h.meant("IDEA", shouted) == ["IDEA"]


def test_the_ai_can_only_choose_conditions_that_exist():
    """His own figures stand, an invented one becomes the app's mark, an unknown figure or industry goes; without a condition there is no search."""
    pick = lambda **more: json.dumps({"say": "", "cards": [{"card": "screen"} | more]})
    raw = pick(industry="Moon", conditions=[{"figure": "roe", "side": "above", "value": 25}, {"figure": "pe", "side": "below", "value": 12}, {"figure": "luck", "side": "above"}, "x"])
    (got,) = h.parse(raw, "companies with roe above 20, not expensive", NAMES)[1]
    assert got == {"card": "screen", "industry": None, "conditions": [{"figure": "roe", "side": "above", "value": 20.0, "typed": True}, {"figure": "pe", "side": "below", "value": 15.0, "typed": False}]}
    assert h.parse(pick(conditions=[]), "good companies", NAMES)[1] == [] and h.parse(pick(conditions="x", industry="Power"), "good companies", NAMES)[1] == []
    (got,) = h.parse(pick(conditions=[{"figure": "profit_growth", "side": "above", "value": -5}, {"figure": "roe", "side": "above", "value": 10}, {"figure": "roe", "side": "below", "value": 25}]), "profit must not shrink by more than -5, and roe from 10 up to 25", NAMES)[1]
    assert [(c["figure"], c["side"], c["value"]) for c in got["conditions"]] == [("profit_growth", "above", -5.0), ("roe", "above", 10.0), ("roe", "below", 25.0)]
    both = json.dumps({"say": "", "cards": [{"card": "compare", "stocks": ["infy", "NOPE", "TCS", "TCS"]}, {"card": "compare", "stocks": ["INFY"]}]})
    assert h.parse(both, "the two big it names", NAMES)[1] == [{"card": "compare", "stocks": ["INFY", "TCS"]}]
    assert h.choose([{"card": "compare", "stocks": ["INFY", "TCS"]}], [{"card": "market"}])[0]["card"] == "compare"


def test_the_market_card(monkeypatch):
    """The indices, and the day's move against what option prices expect; an index that is missing is left out; a failed read says so."""
    at = desk(monkeypatch)
    quotes = {"NIFTY 50": {"last": 25280.4, "change_pct": -0.96}, "SENSEX": {"unavailable": True}, "India VIX": {"last": 12.66, "change_pct": None}}
    at.market = lambda: {"read_at": NOW.timestamp(), "quotes": quotes}
    card = cards.make({"card": "market"}, at)
    assert "within about 0.8%" in words(card) and "-0.96% is larger than that" in words(card) and "not which way" in words(card) and list(card.table["index"]) == ["NIFTY 50", "India VIX"]
    at.market = lambda: {"error": "AUTH_REQUIRED"}
    assert "AUTH_REQUIRED" in words(cards.make({"card": "market"}, at)) and "Not to be read here" in words(cards.make({"card": "market"}, desk(monkeypatch)))


def test_the_search_and_the_comparison_cards(monkeypatch):
    """Conditions above the table, unknown figures counted; two companies side by side with what could not be read named."""
    at = desk(monkeypatch)
    names = {"INFY": {"name": "Infosys", "industry": "Information Technology", "isin": "A"}, "TCS": {"name": "TCS", "industry": "Information Technology", "isin": "B"}, "ITC": {"name": "ITC", "industry": "Fast Moving Consumer Goods", "isin": "C"}}
    at.names = names
    at.companies = lambda: pd.DataFrame({"roe": [30.0, 50.0, 28.0], "debt_to_equity": [0.1, None, 0.0]}, index=["INFY", "TCS", "ITC"]).reindex(columns=list(cards.finder.FIGURES))
    card = cards.make(h.route("it companies with roe above 20 and low debt", NAMES)[0], at)
    said = words(card)
    assert "return on equity %: 20 or more\n" in said and "debt to equity: 0.5 or less (the app's usual mark" in said and "**1** of 2 Information Technology companies" in said and "1 are left out" in said and list(card.table["stock"]) == ["INFY"] and "not a signal" in said
    assert "could not be read just now" in words(cards.make(h.route("companies with a pe below 15", NAMES)[0], at))          # no price at all: no empty result
    card = cards.make({"card": "compare", "stocks": ["INFY", "TCS"]}, at)
    table = card.table.set_index("figure")
    assert "Not known for all: debt to equity." in words(card) and table.loc["usual week, lower end %", "INFY"] < 0 < table.loc["usual week, upper end %", "INFY"]
    assert "Both are in Information Technology." in words(card) and table.loc["return on equity %"].tolist() == [30.0, 50.0] and table.loc["last price", "INFY"] == 1500.0 and "do not say which one will rise" in words(card)
    assert "different industries" in words(cards.make({"card": "compare", "stocks": ["INFY", "ITC"]}, at))
    at.companies = lambda: 1 / 0
    card = cards.make({"card": "compare", "stocks": ["INFY", "TCS"]}, at)
    assert "the filed figures" in words(card) and len(card.table) == 3


def test_a_long_run_of_figures_or_spaces_takes_no_time():
    """Patterns that look at a typed text end quickly on any text."""
    start = h.time.perf_counter()
    for text in ("0" * 1000, "0" + " " * 998 + "0", "entry" + " " * 990, "1," * 500, "₹" * 1000):
        h.numbers(text), h.route(text, NAMES), h.clean(text, set())
    assert h.time.perf_counter() - start < 2


def test_the_guide_knows_every_page_and_every_card_has_its_maker():
    """A page added later needs its line; every card can be drawn; the schema offers exactly these."""
    import app_menu
    assert set(h.PAGES) == {page for _, links in app_menu.GROUPS for page, _, _ in links} and set(cards.MAKE) == set(h.CARDS) and h.STOCK_CARDS <= set(h.CARDS)
    assert "Two forecasts have passed" in h.guide() and tuple(cards.KIND_OF.values()) == tuple(trade_cost.KINDS)


def test_the_quota():
    """Two a minute, then a no, then again."""
    quota = h.Quota(2)
    assert [quota.allow(t) for t in (0, 1, 2, 60.5)] == [True, True, False, True]


QUOTE = {"last_price": 1500.0, "net_change": 15.0, "last_trade_time": str(int(NOW.timestamp() * 1000)), "ohlc": {"low": 1480.0, "high": 1510.0}}
RANGE = {"day": dt.date(2026, 12, 28), "price": 1485.0, "ends": {1: (1460.0, 1512.0), 5: (1425.6, 1550.0), 20: (1350.0, 1640.0)}}


def desk(monkeypatch, *, found=RANGE, reasons=(["bonus ex-date 02 Jan"], ["delivery"]), notes=None, rows=(), **money):
    """A desk on invented data."""
    monkeypatch.setattr(cards, "_found_range", lambda d, s: found)
    monkeypatch.setattr(cards, "_facts", lambda d, s, e: reasons)
    monkeypatch.setattr(cards, "_rows", lambda d, sql, params=(): list(rows))
    settings = {"sb_investment_capital": 1_000_000.0, "sb_max_risk_pct": 1.0, "sb_max_position_pct": 20.0} | money
    return cards.Desk(None, nse_industry.members(), NOW, settings, lambda s: QUOTE, lambda: notes or {})


def words(card):
    """All a card says."""
    return " ".join([card.title, *card.lines, *card.text])


def test_the_size_card(monkeypatch):
    """Typed figures are used; a missing entry is the last price; a missing stop is called an example; the loss with costs stays inside the money at risk."""
    at = desk(monkeypatch, sb_max_position_pct=100.0)
    card = cards.make({"card": "size", "stock": "INFY", "entry": 1500.0, "stop": 1450.0, "risk": 10_000.0}, at)
    shares = int(card.lines[0].split("**")[1].split()[0].replace(",", ""))
    assert 170 < shares < 200 and "example" not in words(card) and card.go[2] == {"size_mode": "Type it", "size_entry": 1500.0, "size_stop": 1450.0, "size_dir": "long"}
    card = cards.make({"card": "size", "stock": "INFY"}, at)
    assert "₹1,440.00 is only an example" in words(card) and "the last price, ₹1,500.00" in words(card) and "₹10,000, 1% of ₹1,000,000" in words(card)
    assert "Type a stop price" in words(cards.make({"card": "size", "stock": "INFY"}, desk(monkeypatch, found=None)))
    for wrong, why in (({"entry": 100.0, "stop": 100.0}, "a distance"), ({"entry": 100.0, "stop": 105.0, "kind": "delivery"}, "selling first"), ({"entry": 100.0, "stop": 95.0, "risk": 2e6}, "more than your capital"), ({"entry": 100.0, "stop": 95.0, "risk": 10.0}, "None: the costs")):
        assert why in words(cards.make({"card": "size"} | wrong, desk(monkeypatch)))


def test_futures_and_options_are_units_not_lots(monkeypatch):
    """Whole lots are said to be needed; an option needs its own premium and stop."""
    said = words(cards.make({"card": "size", "stock": "INFY", "entry": 100.0, "stop": 95.0, "kind": "futures"}, desk(monkeypatch)))
    assert "units**" in said and "whole lots only" in said and "type its premium" in words(cards.make({"card": "size", "stock": "INFY", "kind": "option"}, desk(monkeypatch)))


def test_the_plan_card(monkeypatch):
    """Reward to risk before and after costs, the stop and target beside the usual moves, the warnings, and no promise."""
    card = cards.make({"card": "check", "stock": "INFY", "entry": 1500.0, "stop": 1450.0, "target": 1600.0}, desk(monkeypatch))
    said = words(card)
    assert "Reward to risk 2.00 before costs, 1." in said and "bonus ex-date" in said and "Not checked: delivery" in said and "does not say whether the trade will win" in said and list(card.table["your stop is"]) == ["outside", "inside", "inside"]
    assert "same side as the stop" in words(cards.make({"card": "check", "stock": "INFY", "entry": 1500.0, "stop": 1450.0, "target": 1400.0}, desk(monkeypatch)))
    assert "twice the distance" in words(cards.make({"card": "check", "stock": "INFY", "entry": 1500.0, "stop": 1550.0}, desk(monkeypatch)))


def test_the_smaller_cards(monkeypatch):
    """Price with its time, the range that passed, warnings, the note that stays here, the news reader, today, and doors."""
    note = {"saved_at": NOW, "look_again": NOW.date(), "reason": "cheap", "must_hold": "no debt"}
    said = [{"list_date": dt.date(2026, 12, 28), "members": [{"symbol": "INFY", "call": "up", "strength": 4, "why": "large order"}, {"symbol": "TCS", "call": "none", "strength": 1, "why": "routine"}]}]
    at = desk(monkeypatch, notes={"INFY": [note]}, rows=said)
    make = lambda name, stock="INFY", **more: words(cards.make({"card": name, "stock": stock} | more, at))
    assert "₹1,500.00" in make("price") and "+1.01%" in make("price") and "11:00 today" in make("price")
    assert "Right 8 times in 10" in make("range") and "bonus ex-date" in make("careful") and "Google does not get it" in make("note") and "cheap" in make("note") and "no note" in make("note", "TCS")
    assert "strength 4 of 5" in make("ai") and "large order" in make("ai") and "has no view" in make("ai", "TCS") and "it filed nothing" in make("ai", "WIPRO")
    assert "1 with a clear view" in make("today") and "INFY: better" in make("today") and "look at again: INFY" in make("today")
    assert "Two forecasts have passed" in make("proven") and "Mutual funds" in make("page", page="pages/Mutual_Fund_Analytics.py")
    assert cards.make({"card": "counting"}, at).table.shape[1] == 3
    assert "Nothing on the exchange's lists" in words(cards.make({"card": "careful", "stock": "INFY"}, desk(monkeypatch, reasons=([], []))))


def test_the_list_card(monkeypatch):
    """Every list it stands on with its rule; one that cannot be read is named and hides no other; always unproven."""
    import market_home
    import month_lists
    import not_today
    import ranked_lists
    at = desk(monkeypatch)
    monkeypatch.setattr(ranked_lists, "read_page", lambda repo: {"swing": {"list_date": dt.date(2026, 12, 28), "members": [{"symbol": "INFY", "rank": 3}]}})
    monkeypatch.setattr(month_lists, "read_page", lambda repo: 1 / 0)
    monkeypatch.setattr(market_home, "read_candidates", lambda repo: ([{"symbol": "INFY", "risk_pct": 4.0}], 0, "2026-12-28"))
    monkeypatch.setattr(not_today, "newest", lambda repo: (dt.date(2026, 12, 28), [{"symbol": "INFY"}]))
    said = words(cards.make({"card": "lists", "stock": "INFY"}, at))
    assert "place 3" in said and "yearly high" in said and "monthly lists" in said and "scanner's stocks" in said and "may be weak" in said and cards.UNPROVEN in said
    monkeypatch.setattr(month_lists, "read_page", lambda repo: {})
    assert "none of the newest lists" in words(cards.make({"card": "lists", "stock": "TCS"}, at))


def test_news_owners_and_a_broken_card(monkeypatch):
    """Their tables; a database failure is its kind and no more."""
    import exchange_view
    at = desk(monkeypatch)
    monkeypatch.setattr(exchange_view, "read_stock_news", lambda *a: [])
    monkeypatch.setattr(exchange_view, "read_owner_trades", lambda *a: [])
    monkeypatch.setattr(exchange_view, "news_table", lambda rows: pd.DataFrame(columns=["stock", "filing"]))
    assert "Nothing of the kinds that matter" in words(cards.make({"card": "news", "stock": "INFY"}, at)) and cards.make({"card": "owners", "stock": "INFY"}, at).table is None
    monkeypatch.setattr(exchange_view, "news_table", lambda rows: pd.DataFrame({"stock": ["INFY"], "filing": ["x"]}))
    assert list(cards.make({"card": "news", "stock": "INFY"}, at).table) == ["filing"]
    monkeypatch.setattr(exchange_view, "read_stock_news", lambda *a: (_ for _ in ()).throw(OSError("postgres://secret")))
    assert words(cards.make({"card": "news", "stock": "INFY"}, at)).endswith("Could not be read just now (OSError).")


def page(monkeypatch, answer=None, key="K", ask=None, url="", auth=True):
    """The page; `answer` stands for the helper's answer from Google. Returns the test app with `.sent`, what was asked of it."""
    import streamlit as st
    from streamlit.testing.v1 import AppTest
    st.cache_data.clear()
    st.cache_resource.clear()
    for name in ("DATABASE_URL", "UPSTOX_ANALYTICS_TOKEN", "UPSTOX_TOKEN", "GEMINI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    if key:
        monkeypatch.setenv("GEMINI_API_KEY", key)
    if url:
        monkeypatch.setenv("DATABASE_URL", url)
    sent = []

    def answered(*args, **kw):
        """Google's stand-in."""
        sent.append(args)
        if isinstance(answer, Exception):
            raise answer
        return answer or ("Words.", [])
    monkeypatch.setattr(h, "ask", answered)
    app = AppTest.from_file(str(PAGE), default_timeout=60)
    monkeypatch.setenv("QUANT_ALLOW_INSECURE_LOCAL", "1") if auth else monkeypatch.delenv("QUANT_ALLOW_INSECURE_LOCAL", raising=False)
    app.secrets["APP_ENV"], app.secrets["APP_AUTH_MODE"] = ("development", "disabled") if auth else ("production", "oidc")
    if ask:
        app.session_state["helper_asked"] = ask
    out = app.run()
    out.sent = sent
    return out


def test_the_page_signs_in_first_and_changes_nothing(monkeypatch):
    """The gate comes before everything; no order and no write in the page."""
    text = PAGE.read_text(encoding="utf-8")
    body = [n for n in ast.parse(text).body if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
    assert ast.unparse(body[1]).startswith("st.set_page_config(") and ast.unparse(body[3]) == "require_streamlit_auth(st)"
    assert all(bad not in text for bad in ("import app\n", "place_order", "order/place", "import requests", "INSERT", "UPDATE ", "DELETE"))
    out = page(monkeypatch, auth=False)
    assert not out.exception and not out.title and out.sent == [] and any("Authentication is not configured" in e.value for e in out.error)


def test_a_question_brings_words_and_cards(monkeypatch):
    """A starter, Google's words, the app's card, then a second question that carries the first one's words but no card."""
    out = page(monkeypatch, ("The tests are below.", [{"card": "proven"}]))
    assert not out.exception and out.title[0].value == "Ask the app" and out.sent == [] and "never a price, a note" in out.caption[0].value
    next(b for b in out.button if b.label == "What has passed its test here?").click().run()
    assert not out.exception and any(m.value == "The tests are below." for m in out.markdown) and any("Two forecasts have passed" in m.value for m in out.markdown) and any("Gemini" in c.value for c in out.caption[1:])
    out.chat_input(key="helper_question").set_value("and RSI?").run()
    key, question, names, talk, last = out.sent[1]
    assert question == "and RSI?" and talk == [("What has passed its test here?", "The tests are below.")] and last is None and names["INFY"].startswith("Infosys")
    out.button(key="helper_clear").click().run()
    assert not any(m.value == "The tests are below." for m in out.markdown)


def test_without_google_the_app_answers_alone(monkeypatch):
    """Switched off, no key, or Google busy: the cards come all the same and the reason stands below. Without a database the card says so."""
    out = page(monkeypatch, ask="tell me about INFY", key="")
    assert not out.exception and out.sent[0][0] == ""          # the helper itself says that the key is missing
    out = page(monkeypatch, h.Unanswered("Google is busy"), ask="how far does INFY move")
    assert not out.exception and any("app alone: Google is busy" in c.value for c in out.caption) and any("INFY: how far one stock usually moves" in m.value for m in out.subheader) and any("database is not configured" in m.value for m in out.markdown)
    out = page(monkeypatch)
    out.toggle(key="helper_alone").set_value(True).run()
    out.chat_input(key="helper_question").set_value("what does slippage mean?").run()
    assert out.sent == [] and any("how much worse than planned" in m.value for m in out.markdown)
    out.chat_input(key="helper_question").set_value("good morning").run()
    assert any("I did not understand" in m.value for m in out.markdown)


def test_the_apps_answer_stands_while_google_writes(monkeypatch):
    """What the page holds when Google is asked: words and cards of the app are there. Another choice of cards replaces them, the same one does not."""
    import streamlit as st
    seen = []

    def google(key, question, names, talk, last):
        """Looks at the talk as it is now."""
        seen.append(dict(st.session_state["helper_talk"][-1]))
        return "", [{"card": "counting"}] if question.startswith("what") else []
    out = page(monkeypatch)
    monkeypatch.setattr(h, "ask", google)
    out.chat_input(key="helper_question").set_value("how far does INFY move").run()
    assert not out.exception and seen[0]["cards"][0].title.startswith("INFY") and out.session_state["helper_talk"][-1]["cards"] is seen[0]["cards"] and not out.session_state["helper_talk"][-1]["google"]
    out.chat_input(key="helper_question").set_value("what does break even mean?").run()
    turn = out.session_state["helper_talk"][-1]
    assert "paid all the charges" in turn["words"] and [c["card"] for c in turn["wanted"]] == ["counting"] and len(turn["cards"]) == 1 and len(seen) == 2
    assert not any(b.key.startswith("helper_start") for b in out.button)          # the starters are gone at once


def test_a_search_on_the_page_reads_once_and_again_when_prices_come(monkeypatch):
    """The filings are read once for the same prices; figures without any price, from during the live scan, are not kept for the time after it."""
    import company_search
    import intraday_view
    import scan_guard
    read, scanning = [], [True]
    quotes = {"INFY": {"last_price": 1500.0, "last_trade_time": str(int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000))}}

    def load(repo, day, prices):
        """The figures with what is known of the prices."""
        read.append(len(prices([])))
        return pd.DataFrame({"roe": [30.0], "pe": [10.0]}, index=["INFY"]).reindex(columns=list(company_search.FIGURES))
    monkeypatch.setattr(company_search, "load", load)
    monkeypatch.setattr(intraday_view, "fetch", lambda token, keys: {"quotes": dict(quotes)})
    monkeypatch.setattr(scan_guard, "blocked", lambda now: scanning[0])
    monkeypatch.setattr("production_repository.ProductionRepository", lambda *a, **kw: None)
    out = page(monkeypatch, h.Unanswered("Google is busy"), url="postgresql://x/y")
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "T")
    for _ in range(2):
        out.chat_input(key="helper_question").set_value("companies with roe above 20").run()
    assert not out.exception and read == [0] and any("return on equity %: 20 or more" in m.value for m in out.markdown)
    scanning[0] = False
    out.chat_input(key="helper_question").set_value("companies with roe above 21").run()
    assert not out.exception and read == [0, 1]


def test_two_companies_fit_so_it_asks(monkeypatch):
    """Tata Motors: two buttons, nothing sent; the choice asks again with the symbol."""
    out = page(monkeypatch, ask="is tata motors safe")
    assert out.sent == [] and any("Which one do you mean" in m.value for m in out.markdown)
    out.button(key="helper_0_TMPV").click().run()
    assert not out.exception and out.sent[0][1] == "is tata motors safe (TMPV)" and out.session_state["helper_stock"] == "TMPV"
