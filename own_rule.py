"""One rule the owner sets himself for two weeks: he writes it down, answers for each practice trade begun in that time whether he kept to it, and sees the count at the end. No order, no forecast, no score.

Failure model (written before the code):
- A rule changed on the way would always have been "kept": its words and its beginning cannot be changed, it can only be ended and a new one begun.
- Two rules at once hide which one helped: a second one is offered only when none is going.
- A trade without an answer is not "kept": it is asked for, and the count says how many are open.
- Trades begun before the rule or after its two weeks do not belong to it.
- "I earned more when I kept to it" after nine trades is luck: under ENOUGH answered trades the page says so, and the order of cause is not known.
- A failed write must not look stored: the answer shown is always the stored one.
"""
from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import pandas as pd

import practice
import practice_review as review

LOGGER = logging.getLogger("own_rule")
LENGTH, ENOUGH = dt.timedelta(days=14), practice.ENOUGH
ANSWERS = {"kept": True, "not kept": False, "did not apply": None}
OPEN = "not answered"
IDEAS = "For example: 'I write a stop before I begin', 'No new trade within 30 minutes of a loss', 'I never buy a stock that has already risen 3% today'."


def end_of(rule: Mapping[str, Any]) -> dt.datetime:
    """When it is or was over."""
    last = rule["begun_at"] + LENGTH
    return min(rule["ended_at"], last) if rule["ended_at"] is not None else last


def going(rules: Sequence[Mapping[str, Any]], now: dt.datetime) -> Mapping[str, Any] | None:
    """The rule whose two weeks run now."""
    return next((r for r in rules if end_of(r) > now), None)


def trades_of(rule: Mapping[str, Any], trades: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The practice trades begun in its time, the oldest first."""
    return sorted((t for t in trades if rule["begun_at"] <= t["entered_at"] < end_of(rule)), key=lambda t: t["entered_at"])


def count(rule: Mapping[str, Any], trades: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """{"trades", "open": without an answer, "kept", "broken", "made": {True, False: rupees after costs of the ended ones}, "ended": {True, False: how many}}."""
    mine, given = trades_of(rule, trades), rule["answers"]
    said = {way: [t for t in mine if t["trade_id"] in given and given[t["trade_id"]] is way] for way in (True, False)}
    over = {way: [review.after(t) for t in found if t["left_at"] is not None] for way, found in said.items()}
    return {"trades": len(mine), "open": sum(t["trade_id"] not in given for t in mine), "kept": len(said[True]), "broken": len(said[False]), "made": {way: sum(x) for way, x in over.items()}, "ended": {way: len(x) for way, x in over.items()}}


def words(found: Mapping[str, Any]) -> str:
    """The count as a sentence or two."""
    if not found["trades"]:
        return "No practice trade was begun in its time yet."
    told = found["kept"] + found["broken"]
    text = f"Kept in **{found['kept']} of {told}** trades." if told else "No trade has been counted yet."
    if found["open"]:
        text += f" {found['open']} {'waits' if found['open'] == 1 else 'wait'} for your answer."
    if all(found["ended"].values()):
        text += f" After costs: {practice.rupees(found['made'][True])} in the {found['ended'][True]} ended where you kept to it, {practice.rupees(found['made'][False])} in the {found['ended'][False]} where you did not."
        if sum(found["ended"].values()) < ENOUGH:
            text += " So few trades can be luck: what counts here is whether you kept to it."
    return text


def _answers(st: Any, rule: Mapping[str, Any], trades: Sequence[Mapping[str, Any]], keep: Callable[..., Any]) -> None:
    """One line a trade with its answer; a change is stored at once."""
    names = {kept: name for name, kept in ANSWERS.items()}
    for t in reversed(trades_of(rule, trades)):
        stored = names[rule["answers"][t["trade_id"]]] if t["trade_id"] in rule["answers"] else OPEN
        left, right = st.columns([4, 1], vertical_alignment="center")
        left.markdown(f"**{t['label']}**, begun {t['entered_at'].astimezone(practice.IST):%d %b, %H:%M}" + ("" if t["left_at"] is None else f", ended {practice.rupees(review.after(t))} after costs"))
        choices = ([OPEN] if stored == OPEN else []) + list(ANSWERS)
        said = right.selectbox(f"Did I keep to my rule? {t['label']}", choices, index=choices.index(stored), key=f"rule_{rule['rule_id']}_{t['trade_id']}_{stored}_{st.session_state.get('rule_try', 0)}", label_visibility="collapsed")
        if said != stored:
            try:
                keep(rule["rule_id"], t["trade_id"], ANSWERS[said])
            except Exception as exc:
                LOGGER.warning("an answer was not stored (%s)", type(exc).__name__)
                st.session_state["rule_problem"] = f"The answer for {t['label']} was not stored ({type(exc).__name__}). Choose it again."
                st.session_state["rule_try"] = st.session_state.get("rule_try", 0) + 1          # a new box: the old one would go on showing what was not stored
            st.rerun()


def show(st: Any, book: Any, owner: Callable[[], str], trades: Sequence[Mapping[str, Any]], now: dt.datetime) -> None:
    """This part of the page."""
    st.subheader("My own rule for two weeks")
    if done := st.session_state.pop("rule_done", None):
        st.success(done)
    if problem := st.session_state.pop("rule_problem", None):
        st.error(problem)
    try:
        rules = book.own_rules(owner())
    except Exception as exc:
        LOGGER.warning("own rules not read (%s)", type(exc).__name__)
        st.warning(f"Your rule could not be read ({type(exc).__name__}).")
        return
    rule = going(rules, now)
    if rule is None:
        st.caption("Pick one habit, write it as a rule, and answer after each practice trade whether you kept to it. One rule at a time: with two you would not know which one helped.")
        with st.form("rule_form", clear_on_submit=False):
            text = st.text_input("My rule", key="rule_words", max_chars=200, help=IDEAS)
            if st.form_submit_button("Begin the two weeks"):
                try:
                    book.begin_rule(owner(), text)
                except Exception as exc:
                    LOGGER.warning("a rule was not stored (%s)", type(exc).__name__)
                    st.error(f"{exc}." if isinstance(exc, ValueError) else f"It could not be kept ({type(exc).__name__}).")
                else:
                    st.session_state["rule_done"] = "Begun. Every practice trade of the next 14 days belongs to it."
                    st.rerun()
        st.caption(IDEAS)
    else:
        day = (now - rule["begun_at"]).days + 1
        st.text(f"“{rule['words']}”")
        st.markdown(f"Day {day} of {LENGTH.days}, until {end_of(rule).astimezone(practice.IST):%a %d %b, %H:%M}. {words(count(rule, trades))}")
        _answers(st, rule, trades, lambda *a: book.answer_rule(owner(), *a))
        if st.button("End this rule now", key=f"rule_end_{rule['rule_id']}", help="Its answers stay. Afterwards you can begin another one."):
            try:
                book.end_rule(owner(), rule["rule_id"])
            except Exception as exc:
                LOGGER.warning("a rule was not ended (%s)", type(exc).__name__)
                st.error(f"It could not be ended ({type(exc).__name__}).")
            else:
                st.session_state["rule_done"] = "Ended. It stands under 'Earlier rules'."
                st.rerun()
    if earlier := [r for r in rules if r is not rule]:
        with st.expander(f"Earlier rules ({len(earlier)})"):
            rows = []
            for r in earlier:
                found = count(r, trades)
                rows.append({"rule": r["words"], "from": r["begun_at"].astimezone(practice.IST).strftime("%d %b %Y"), "to": end_of(r).astimezone(practice.IST).strftime("%d %b %Y"), "trades": found["trades"], "kept": found["kept"], "not kept": found["broken"], "not answered": found["open"],
                             "kept, after costs ₹": round(found["made"][True]), "not kept, after costs ₹": round(found["made"][False])})
            st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
            if answerable := [r for r in earlier if trades_of(r, trades)]:
                waiting = next((n for n, r in enumerate(answerable) if count(r, trades)["open"]), 0)
                one = answerable[st.selectbox("Answer or put right", range(len(answerable)), index=waiting, format_func=lambda n: f"{answerable[n]['words']} ({count(answerable[n], trades)['open']} not answered)", key="rule_earlier")]
                _answers(st, one, trades, lambda *a: book.answer_rule(owner(), *a))
