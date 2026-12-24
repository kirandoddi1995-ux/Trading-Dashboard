"""news_sentiment: transparent word-list headline scoring, negation, phrases, recency summary, wiring into company_news."""
import datetime as dt
import math

import company_news
import news_sentiment as ns

NOW = dt.datetime(2026, 12, 14, 12, 0, tzinfo=dt.timezone.utc)

# Hand-written by the author with the lexicon in view: a regression set, NOT an independent accuracy measure.
LABELLED = [
    ("Acme Q2 profit jumps 30%", "POSITIVE"), ("Acme bags Rs 500 crore order", "POSITIVE"),
    ("Acme narrows loss in Q2", "POSITIVE"), ("Brokerage upgrades Acme to buy, raises target", "POSITIVE"),
    ("Acme shares hit record high on strong demand", "POSITIVE"), ("Acme gets approval for new plant", "POSITIVE"),
    ("Acme turns profitable in third quarter", "POSITIVE"), ("Acme beats estimates as revenue grows", "POSITIVE"),
    ("Acme shares plunge after SEBI probe", "NEGATIVE"), ("Acme profit falls 20% on weak demand", "NEGATIVE"),
    ("Acme fails to meet estimates", "NEGATIVE"), ("Brokerage downgrades Acme, cuts target", "NEGATIVE"),
    ("Acme promoter faces fraud case, shares slump", "NEGATIVE"), ("Acme hit by penalty and plant shutdown", "NEGATIVE"),
    ("Acme misses estimates, stock tumbles", "NEGATIVE"), ("Acme CFO resigns amid concern over accounts", "NEGATIVE"),
    ("Acme board meeting on Friday", "NEUTRAL"), ("Acme to hold analyst call", "NEUTRAL"),
    ("Will Acme surge this week?", "NEUTRAL"), ("", "NEUTRAL"),
]


def test_labelled_regression_set_scores_as_written():
    """Every hand-written headline gets its expected label (a regression guard on the word list, not an accuracy claim)."""
    wrong = [(title, want, ns.score_headline(title)["label"]) for title, want in LABELLED if ns.score_headline(title)["label"] != want]
    assert wrong == []


def test_score_is_bounded_symmetric_and_explains_itself():
    """Scores stay inside (-1, 1), mirror for opposite words, and `hits` names what produced them."""
    up, down = ns.score_headline("Acme surge, rally, soar, jump, beat"), ns.score_headline("Acme plunge, crash, slump, fraud, default")
    assert 0.9 < up["score"] < 1 and -1 < down["score"] < -0.9
    assert math.isclose(ns.score_headline("surge")["score"], -ns.score_headline("plunge")["score"])
    assert ns.score_headline("Acme profit jumps")["hits"] == ["profit jumps"]


def test_negation_flips_within_three_words_and_not_beyond():
    """'not falling' is good; a negator four words before the hit does not flip it."""
    assert ns.score_headline("profit not falling")["score"] > 0
    assert ns.score_headline("no further slump seen")["score"] > 0
    assert ns.score_headline("not at all in the least bit weak")["score"] < 0  # too far away: stays negative
    assert ns.score_headline("no major recent news of slump")["score"] < 0      # negator is 5 words back: not flipped
    assert ns.score_headline("no major news slump")["score"] > 0                 # 3 words back: flipped


def test_phrases_win_over_single_words():
    """'narrows loss' is positive although 'loss' alone is negative; 'misses estimates' is stronger than 'misses'."""
    assert ns.score_headline("loss widens")["score"] < 0 < ns.score_headline("Acme narrows loss")["score"]
    assert ns.score_headline("Acme misses estimates")["raw"] == -2.0
    assert ns.score_headline("loss")["raw"] == -1.5 and ns.score_headline("drop")["raw"] == -1.0


def test_questions_count_a_quarter_and_non_text_is_neutral():
    """A question headline is damped to neutral; None, numbers and empty text are neutral with no hits."""
    assert ns.score_headline("Will Acme surge?")["label"] == "NEUTRAL" and ns.score_headline("Acme surge")["label"] == "POSITIVE"
    for bad in (None, 5, "", "   "):
        assert ns.score_headline(bad) == {"score": 0.0, "label": "NEUTRAL", "hits": [], "raw": 0.0}


def test_annotate_copies_and_adds_label_and_score():
    """annotate leaves the input untouched and adds `sentiment` and `score` to copies."""
    items = [{"title": "Acme profit jumps", "time": NOW}]
    out = ns.annotate(items)
    assert "sentiment" not in items[0] and out[0]["sentiment"] == "POSITIVE" and out[0]["score"] > 0.5 and out[0]["time"] == NOW


def test_summary_weights_recent_headlines_more_and_reports_coverage():
    """Today's bad headline outweighs a 9-day-old good one; counts and statuses are explicit."""
    items = [{"title": "Acme plunge on fraud probe", "time": NOW - dt.timedelta(hours=2)},
             {"title": "Acme surge on record profit", "time": NOW - dt.timedelta(days=9)},
             {"title": "Acme board meeting", "time": NOW - dt.timedelta(days=1)}]
    out = ns.summarise(items, NOW)
    assert out["status"] == "OK" and out["label"] == "NEGATIVE" and out["score"] < -0.3 and out["used"] == 3
    assert out["counts"] == {"POSITIVE": 1, "NEGATIVE": 1, "NEUTRAL": 1} and out["consumed_by_scoring"] is False
    assert ns.summarise(items[:2], NOW)["status"] == "LOW_COVERAGE"
    assert ns.summarise([], NOW) == {"status": "NO_HEADLINES", "score": None, "label": None, "counts": {"POSITIVE": 0, "NEGATIVE": 0, "NEUTRAL": 0},
                                     "used": 0, "future_ignored": 0, "undated_ignored": 0, "consumed_by_scoring": False}


def test_summary_is_point_in_time_and_ignores_undated_items():
    """A headline dated after `now` is ignored (counted), as is one without a time zone or a time."""
    items = [{"title": "Acme surge", "time": NOW + dt.timedelta(minutes=1)},
             {"title": "Acme crash", "time": dt.datetime(2026, 12, 14, 11, 0)},
             {"title": "Acme crash"}, {"title": "Acme surge", "time": NOW}]
    out = ns.summarise(items, NOW)
    assert out["used"] == 1 and out["future_ignored"] == 1 and out["undated_ignored"] == 2 and out["label"] == "POSITIVE"
    assert ns.summarise(items, NOW + dt.timedelta(minutes=2))["future_ignored"] == 0


def test_half_life_is_three_days():
    """Equal and opposite headlines 3 days apart weigh 2 to 1: the newer one wins by exactly that ratio."""
    items = [{"title": "Acme surge", "time": NOW - dt.timedelta(days=3)}, {"title": "Acme plunge", "time": NOW}]
    out = ns.summarise(items, NOW)
    up, down = ns.score_headline("Acme surge")["score"], ns.score_headline("Acme plunge")["score"]
    assert math.isclose(out["score"], round((0.5 * up + down) / 1.5, 4), abs_tol=1e-4)


def test_company_news_wires_sentiment_into_items_and_headlines():
    """company_news.parse labels each headline and headlines() carries a summary; a failure stays 'unavailable'."""
    rss = ("<rss><channel><item><title>Acme profit jumps 30% - X</title><source>X</source>"
           "<pubDate>Mon, 14 Dec 2026 08:00:00 GMT</pubDate><link>l</link></item></channel></rss>")
    items = company_news.parse(rss, NOW)
    assert items[0]["sentiment"] == "POSITIVE" and items[0]["tag"] == "RESULTS"

    class Response:
        """Minimal streaming response."""
        def raise_for_status(self): """No error."""
        def iter_content(self, size): """One chunk."""; yield rss.encode()
        def close(self): """No-op."""

    class Client:
        """Returns the response above."""
        def get(self, *args, **kwargs): """Always the same feed."""; return Response()

    out = company_news.headlines(Client(), "Acme Ltd", "ACME", NOW)
    assert out["sentiment"]["label"] == "POSITIVE" and out["sentiment"]["status"] == "LOW_COVERAGE"


def test_inflections_are_listed_by_hand_and_wrong_words_do_not_score():
    """'rallies', 'risen', 'banned', 'losers' score; 'wind' (from win+d) and other made-up forms do not."""
    for word, sign in (("rallies", 1), ("risen", 1), ("beaten", 1), ("banned", -1), ("fallen", -1), ("losers", -1), ("rallied", 1)):
        assert ns.score_headline(f"Acme {word}")["score"] * sign > 0, word
    for word in ("wind", "wines", "bagd", "topd", "rised", "riseed"):
        assert ns.score_headline(f"Acme {word}")["hits"] == [], word
    assert ns.score_headline("Suzlon wind turbine order from NTPC")["label"] == "NEUTRAL"
    assert ns.score_headline("Stock rallies 6%")["label"] == "POSITIVE" and ns.score_headline("Top losers: XYZ, ABC")["label"] == "NEGATIVE"


def test_ambiguous_words_do_not_decide_a_headline():
    """cut, top, record, bonus, bag, fine alone are neutral; a rate cut is neutral; real phrases still count."""
    for title in ("Acme to cut ribbon at new plant", "RBI cuts repo rate", "Top management reshuffle at Acme", "Record date for dividend announced",
                  "Employee bonus at Acme", "Wildcraft bag launch", "Acme to fine-tune strategy"):
        assert ns.score_headline(title)["label"] == "NEUTRAL", title
    assert ns.score_headline("Acme cuts guidance")["label"] == "NEGATIVE" and ns.score_headline("Acme record revenue")["label"] == "POSITIVE"


def test_fail_words_are_hits_not_negators():
    """'failed audit, faces probe' and 'Bank fails, loss widens' stay negative: a failure word does not flip later hits."""
    assert ns.score_headline("Firm failed audit, faces probe")["label"] == "NEGATIVE"
    assert ns.score_headline("Bank fails, loss widens")["label"] == "NEGATIVE"


def test_negation_stops_at_punctuation_and_conjunctions_and_ignores_no_before_a_number():
    """'No.1 player surges', 'Not just revenue, profit jumps' and 'No change in guidance, shares jump' are not flipped."""
    assert ns.score_headline("No.1 player surges")["label"] == "POSITIVE"
    assert ns.score_headline("Not just revenue, profit jumps")["label"] == "POSITIVE"
    assert ns.score_headline("No change in guidance, shares jump")["label"] == "POSITIVE"
    assert ns.score_headline("Acme not weak but strong")["raw"] == 1.0 + 0.5   # 'not weak' flips; 'but' ends it; 'strong' is weak-positive


def test_hyphenated_and_overlapping_phrases():
    """52-week high/low and record-breaking work; the stronger later phrase wins in 'Record profit falls 12%'; 'loss narrows' is good."""
    assert ns.score_headline("Acme hits 52-week high")["raw"] == 1.5 and ns.score_headline("Acme at 52 week low")["raw"] == -1.5
    assert ns.score_headline("Acme record-breaking quarter")["label"] == "POSITIVE"
    assert ns.score_headline("Record profit falls 12%")["label"] == "NEGATIVE"
    assert ns.score_headline("Q2 loss narrows to Rs 50 crore")["label"] == "POSITIVE" and ns.score_headline("Q2 loss widens")["label"] == "NEGATIVE"


def test_very_old_headline_still_gives_a_number():
    """An item thousands of days old does not underflow the weight to zero: the mean stays a number."""
    out = ns.summarise([{"title": "Acme surge", "time": NOW - dt.timedelta(days=100000)}], NOW)
    assert out["used"] == 1 and out["score"] is not None


def test_neutral_headlines_have_no_hits_and_failure_words_are_not_negators():
    """A rate cut or ribbon cut records no hit; 'fails audit probe' keeps both words negative; plain 'win' is positive."""
    for title in ("RBI cuts repo rate", "Acme to cut ribbon", "Acme cuts stake in unit"):
        assert ns.score_headline(title)["hits"] == [], title
    assert ns.score_headline("Acme fails audit probe")["raw"] == -2.0
    assert ns.score_headline("Acme win")["label"] == "POSITIVE" and ns.score_headline("Acme job cuts")["label"] == "NEGATIVE"


def test_typographic_apostrophe_keeps_the_negator():
    """RSS titles use U+2019: "isn’t weak" must score like "isn't weak" (positive), not split into "isn" and "t"."""
    straight, curly = ns.score_headline("Acme isn't weak"), ns.score_headline("Acme isn’t weak")
    assert straight["score"] == curly["score"] > 0
