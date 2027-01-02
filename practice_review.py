"""What the owner's ended practice trades say about the way he trades: by stock, kind, weekday and hour, how long it was held, whether it began right after a loss, the longest losing run, the fall from his own top, and whether he kept to the plan he wrote when he began. Pure arithmetic on `practice.result`; no order, no forecast.

Failure model (written before the code):
- A group of three trades looks like a discovery ("I win on Tuesdays"): every group under ENOUGH trades says "mostly luck", and with many groups one of them looks good by chance alone; the page says so.
- A profit factor without a loss is not infinite skill: it is left blank.
- The plan is judged after the fact with a plan that was changed: it cannot be, the database never changes a written stop.
- A trade without a stop is not "plan kept": it is its own line.
- A stop that is hit costs a little more than planned (the next seller, the charges): only a loss beyond MORE times the planned one counts as not kept.
- A trade begun while another was still open is not "after a loss": only a loss already taken, at most SOON before, counts, and never the trade itself.
- The line that cost the most is picked from many lines, so luck alone would always find one: it needs FEW_LINE trades, a loss, and it is not the whole list, nor "every other trade", which is no habit; the page says that luck may have made it.
- The size is judged by today's settings, since the settings of that day are not stored: the page says so.
- The number of trades needed is worked out from the trades there are: with few of them it is rough itself, so none is given under FEW_LINE.
- An option bought without a stop can lose all it cost: that is the planned loss then, not unknown.
"""
from __future__ import annotations

import datetime as dt
import math
import re
import statistics
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

import pandas as pd

import practice
import risk_more

ENOUGH, MORE, SAME = practice.ENOUGH, 1.25, 3          # SAME: so many open trades the same way in one sector are one large bet
SOON, FEW_LINE = dt.timedelta(minutes=30), 5
HELD = ((dt.timedelta(minutes=10), "under 10 minutes"), (dt.timedelta(hours=1), "10 minutes to an hour"))
HELD_LONGER = ("longer, the same day", "1 to 7 days", "over a week")
RUSHED, CALM = "within 30 minutes of a loss", "every other trade"
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
KINDS = {"share": "Shares", "future": "Futures", "option": "Options"}
NO_STOP, TOO_LARGE, LOST_MORE, KEPT = "no stop was written", "the size was over the limit", "it lost more than planned", "kept"


def name_of(trade: Mapping[str, Any]) -> str:
    """The stock or index behind a trade, from its label ("AAA 105 call 29 Dec 2026", "AAA Jan future")."""
    label = str(trade["label"])
    if trade["kind"] == "option":
        return re.sub(r" \d+(?:\.\d+)? (?:call|put)\b.*$", "", label)
    return re.sub(r"\d\d[A-Z]{3}FUT$", "", re.split(r"[ ,(]", label)[0]) if trade["kind"] == "future" else label


def _day(moment: dt.datetime) -> dt.date:
    """The Indian day of a stored time."""
    return moment.astimezone(practice.IST).date()


def after(trade: Mapping[str, Any]) -> float:
    """What an ended trade made after costs."""
    return practice.result(trade, float(trade["leave"]), _day(trade["left_at"]))["after"]


def planned_loss(trade: Mapping[str, Any]) -> float | None:
    """The rupees lost when the written stop is reached, costs in; an option without a stop can lose what it cost; None when nothing was planned."""
    if trade.get("stop") is None and trade["kind"] != "option":
        return None
    leave = 0.0 if trade.get("stop") is None else float(trade["stop"])
    day = _day(trade["left_at"]) if trade["left_at"] is not None else _day(trade["entered_at"])
    return -practice.result(trade, leave, day)["after"]


def held(trade: Mapping[str, Any]) -> str:
    """How long an ended trade was held, in words."""
    span, days = trade["left_at"] - trade["entered_at"], (_day(trade["left_at"]) - _day(trade["entered_at"])).days
    return next((words for top, words in HELD if span < top), HELD_LONGER[0 if not days else 1 if days <= 7 else 2])


def after_loss(trade: Mapping[str, Any], others: Iterable[Mapping[str, Any]]) -> str:
    """Did it begin soon after another trade was left with a loss?"""
    return RUSHED if any(t is not trade and dt.timedelta(0) <= trade["entered_at"] - t["left_at"] <= SOON and after(t) < 0 for t in others) else CALM


def line(results: Sequence[float]) -> dict[str, Any]:
    """One group of results in rupees after costs."""
    won, lost = [r for r in results if r > 0], [r for r in results if r <= 0]
    return {"trades": len(results), "won %": 100.0 * len(won) / len(results), "after costs, ₹": sum(results), "a trade, ₹": sum(results) / len(results), "gains for each rupee lost": sum(won) / -sum(lost) if sum(lost) < 0 else None, "what it says": "mostly luck" if len(results) < ENOUGH else "worth a look"}


def groups(ended: Sequence[Mapping[str, Any]]) -> dict[str, pd.DataFrame]:
    """{way of looking: one line a group}; days and hours in their own order, the rest by the number of trades."""
    lost = [t for t in ended if after(t) < 0]
    ways: dict[str, Callable[[Mapping[str, Any]], str]] = {"Stock": name_of, "Kind": lambda t: KINDS[t["kind"]], "Weekday": lambda t: DAYS[_day(t["entered_at"]).weekday()], "Hour it began": lambda t: f"{t['entered_at'].astimezone(practice.IST):%H}:00", "Way": lambda t: "bought" if t["bought_first"] else "sold first",
                                                            "How long held": held, "After a loss": lambda t: after_loss(t, lost)}
    behind = lambda t: t["behind_key"] or t["instrument_key"]          # noqa: E731  a share, its futures and its options are one stock
    named: dict[str, str] = {}
    for t in ended:
        named[behind(t)] = min(named.get(behind(t), name_of(t)), name_of(t), key=lambda n: (len(n), n))
    ways["Stock"] = lambda t: named[behind(t)]
    out = {}
    for way, of in ways.items():
        parts: dict[str, list[float]] = {}
        for t in ended:
            parts.setdefault(of(t), []).append(after(t))
        lines = sorted(({way: k, **line(results)} for k, results in parts.items()), key=lambda r: str(r[way]))
        order = DAYS if way == "Weekday" else [words for _, words in HELD] + list(HELD_LONGER) if way == "How long held" else ()
        lines.sort(key=(lambda r, order=order, way=way: order.index(r[way])) if order else (lambda r: 0) if way.startswith("Hour") else lambda r: -r["trades"])
        out[way] = pd.DataFrame(lines)
    return out


def costliest(found: Mapping[str, pd.DataFrame]) -> str:
    """The line of the tables that lost the most rupees, in a sentence; "" when no line with enough trades lost."""
    lines = [(r["after costs, ₹"], way, r[way], r["trades"], table["trades"].sum(), table["after costs, ₹"].sum()) for way, table in found.items() for r in table.to_dict("records")
             if r["trades"] >= FEW_LINE and r["after costs, ₹"] < 0 and len(table) > 1 and r[way] != CALM]
    if not lines:
        return ""
    lost, way, name, trades, every, total = min(lines, key=lambda x: x[0])
    return f"**What cost you the most: {way.lower()}, {name}.** {trades} of {every} trades, ₹{-lost:,.0f} lost. Without them the sum would be {practice.rupees(total - lost)}. " + (
        "So few trades can be plain bad luck: watch it, do not act on it yet." if trades < ENOUGH else "Look at these trades one by one: is there a habit behind them?")


def run(ended: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """{"longest", "now": losses in a row; "usual": what chance alone brings with this share of losses, None without a loss and a gain; "fall": rupees below the own top now; "deepest"} in the order the trades ended."""
    results = [after(t) for t in sorted(ended, key=lambda t: t["left_at"])]
    longest = now = 0
    total = top = deepest = 0.0
    for r in results:
        now = now + 1 if r <= 0 else 0
        total += r
        longest, top = max(longest, now), max(top, total)
        deepest = max(deepest, top - total)
    lose = sum(r <= 0 for r in results) / len(results) if results else 0.0
    return {"longest": longest, "now": now, "usual": risk_more.usual_streak(lose, len(results)) if 0 < lose < 1 else None, "fall": top - total, "deepest": deepest}


def trades_needed(results: Sequence[float]) -> int | None:
    """How many trades it takes until an average like this one can be told from luck (4 times in 5, at the usual 5% chance of a mistake), if it and the swings stay as they are. None without a swing or an average."""
    if len(results) < 2:
        return None
    mean, swing = sum(results) / len(results), statistics.stdev(results)
    return math.ceil(((1.96 + 0.84) * swing / mean) ** 2) if mean and swing else None


def needed_words(results: Sequence[float]) -> str:
    """The same as a sentence; "" when nothing can be said."""
    if len(results) < FEW_LINE or not (need := trades_needed(results)):
        return ""
    made, have = sum(results) / len(results), len(results)
    text = f"**Skill or luck?** Your trades made {practice.rupees(made)} each on average and swing by about ₹{statistics.stdev(results):,.0f}. "
    if need > 5000:
        return text + "That average is so close to nothing that thousands of trades would not settle it."
    return text + (f"It takes about {need:,} trades like these before such an average can be told from luck; you have {have:,}." if have < need else f"About {need:,} trades are enough to tell such an average from luck, and you have {have:,}: it is probably not luck alone. That says nothing about the next one.")


def plan_kept(trade: Mapping[str, Any], limit: float) -> list[str]:
    """What was not as planned in an ended trade, or [KEPT]. `limit`: the rupees one trade may lose, 0 when not known."""
    found, planned = [NO_STOP] if trade.get("stop") is None else [], planned_loss(trade)
    if planned is None:
        return found
    if 0 < limit * 1.02 < planned:
        found.append(TOO_LARGE)
    if -after(trade) > planned * MORE:
        found.append(LOST_MORE)
    return found or [KEPT]


def plan_words(ended: Sequence[Mapping[str, Any]], limit: float) -> str:
    """How often the plan was kept, in a sentence or two."""
    if not ended:
        return ""
    said = [plan_kept(t, limit) for t in ended]
    count = Counter(why for one in said for why in one)
    kept, cost = count.pop(KEPT, 0), -sum(after(t) + (planned_loss(t) or 0.0) for t, one in zip(ended, said, strict=True) if LOST_MORE in one)
    text = f"**{kept} of {len(ended)}** went by the plan."
    if count:
        text += " Not so: " + "; ".join(f"{why} ({n})" for why, n in count.most_common()) + "."
    return text + (f" Not leaving at the stop cost you ₹{cost:,.0f} more than planned." if cost > 0 else "")


def stop_reached(trade: Mapping[str, Any], price: float) -> bool:
    """Is an open trade at or beyond its written stop?"""
    return trade.get("stop") is not None and (price <= float(trade["stop"]) if trade["bought_first"] else price >= float(trade["stop"]))


def one_bet(going: Iterable[Mapping[str, Any]], sector: Mapping[str, str]) -> list[str]:
    """A sentence for each sector in which SAME or more open trades look the same way. `sector`: {instrument key of the stock: its sector}; an index has none."""
    found: dict[tuple[str, bool], list[str]] = {}
    going = list(going)
    for t in going:
        if of := sector.get(t["instrument_key"] if t["kind"] == "share" else t["behind_key"]):
            rise = bool(t["bought_first"]) != (t["kind"] == "option" and not t["is_call"])
            found.setdefault((of, rise), []).append(name_of(t))
    return [f"**{len(names)} of your {len(going)} open trades need {of} to {'rise' if rise else 'fall'}** ({', '.join(sorted(set(names)))}). One piece of bad news for that sector hits all of them together: count them as one large trade."
            for (of, rise), names in sorted(found.items()) if len(names) >= SAME]


def show(st: Any, trades: Sequence[Mapping[str, Any]], capital: float, risk_pct: float) -> None:
    """This part of the page, once a trade has ended."""
    ended = [t for t in trades if t["left_at"] is not None]
    if not ended:
        return
    limit = capital * risk_pct / 100.0 if capital > 0 and risk_pct > 0 else 0.0
    st.subheader("Did I follow my plan?")
    st.markdown(plan_words(ended, limit))
    st.caption("The plan is the stop you write when you begin: where you leave with a loss. It cannot be changed afterwards."
               + (f" The size is measured against your limit of today, ₹{limit:,.0f} a trade." if limit else " Without your money and risk in Settings the size cannot be judged."))
    st.subheader("What my trades show")
    all_of, row = line([after(t) for t in ended]), run(ended)
    a, b, c = st.columns(3)
    factor = all_of["gains for each rupee lost"]
    a.metric("Gains for each rupee lost", "n/a" if factor is None else f"{factor:.2f}", "above 1 earns money", delta_color="off", delta_arrow="off", help="Also called the profit factor: all gains after costs divided by all losses.")
    b.metric("Losses in a row, the most", row["longest"], f"{row['usual']} are normal by chance" if row["usual"] is not None else f"{row['now']} now", delta_color="off", delta_arrow="off")
    c.metric("Below my own top now", f"₹{row['fall']:,.0f}", f"deepest ₹{row['deepest']:,.0f}", delta_color="off", delta_arrow="off")
    found = groups(ended)
    if said := costliest(found):
        st.markdown(said)
    if said := needed_words([after(t) for t in ended]):
        st.markdown(said)
    way = st.pills("Look by", list(found), default=next(iter(found)), key="review_way") or next(iter(found))
    number = st.column_config.NumberColumn
    st.dataframe(found[way], hide_index=True, width="stretch", column_config={"won %": number(format="%.0f"), "after costs, ₹": number(format="%,.0f"), "a trade, ₹": number(format="%,.0f"), "gains for each rupee lost": number(format="%.2f")})
    st.caption(f"A group under {ENOUGH} trades is mostly luck. With this many groups one of them nearly always looks good by chance, so do not change your way of trading because of one line.")
