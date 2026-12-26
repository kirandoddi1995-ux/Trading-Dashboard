"""PREREG9: guess from the reasons behind a move which stocks do better than the rest over five sessions, and check it. Rules fixed in PREREG9_REASONS_2026-12-25.md.

`--study`: the registered looks on past years (prints counts, shares, means and intervals, never a stock or a price). `--confirm a,b`: the years kept aside, only for reasons that were RIGHT. Default: store the guesses of the last closed session before the next one opens, with the score of those made five sessions earlier.
Failure model (written before the code):
- A guess may use only sessions up to its own. A test cuts the future off and expects the same guesses.
- UP and DOWN must be mirror images: a test turns every move round and expects the sides swapped.
- An unadjusted split or bonus is a false news day: a step outside JUMP makes the stock unusable while it is in any window used.
- A late run would know the next session: refused from 09:00 of the weekday after. A stored day is never changed.
- A half-read universe has another average: under MIN_SHARE of the stocks nothing is stored and the run fails.
- The public log gets no price and no stock's name.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd

import ranked_lists as rl
from paper_models import _seed

log = logging.getLogger("reason_guesses")

VERSION, LANE = "prereg9-v1", "models"
START = dt.date(2026, 12, 28)                                         # guesses of earlier sessions are trial days, never counted
JUDGED = ("sector", "news", "money", "noise", "trend", "together")
FORWARD = (*JUDGED, "results", "delivery", "futures")
VOTERS = JUDGED[:-1]
FIRST = (dt.date(2019, 1, 1), dt.date(2023, 12, 31))
ASIDE = (dt.date(2024, 1, 1), dt.date(2026, 12, 16))
RESULTS = (dt.date(2025, 4, 1), dt.date(2026, 12, 16))
HELD, ALSO = 5, (1, 20)
USUAL, VOLUME, LONG, SKIP, MIN_STOCKS, MIN_GROUP = 60, 20, 252, 21, 60, 5
JUMP = rl.JUMP
COST_PCT, MIN_GUESSES, MIN_DAYS, LOOK, MIN_SHARE = 0.40, 5, 120, 125, 0.95
BLOCKS, SEED = (10, 21, 63), 20261225
HISTORY_DAYS = 420                                                    # calendar days: more than 252 sessions
Frame = pd.DataFrame
STORED_SQL = "SELECT list_date, members FROM quant_app.ranked_lists WHERE lane = %s AND version = %s ORDER BY list_date"
FACTS_SQL = "SELECT trade_date, symbol, value, detail FROM quant_app.exchange_daily_facts WHERE kind = %s AND trade_date > %s ORDER BY trade_date"


def frames(bars: Mapping[str, Frame]) -> dict[str, Frame]:
    """{"O", "C", "V"}: one row a session, one column a stock. A session is a day on which at least half of the stocks listed by then have a close."""
    wide = {a: pd.DataFrame({s: b[n].astype(float) for s, b in sorted(bars.items())}) for a, n in (("O", "Open"), ("C", "Close"), ("V", "Volume"))}
    close = wide["C"].where(wide["C"] > 0)
    listed = close.ffill().notna().sum(axis=1)
    keep = close.notna().sum(axis=1) * 2 >= listed.clip(lower=1)
    return {a: w.where(w > 0)[keep] for a, w in wide.items()}


def moves(f: Mapping[str, Frame]) -> dict[str, Frame]:
    """step: a session's return, blank over a jump. own: less the average stock's. size: own / its usual size before. heavy: volume / its mean before."""
    ratio = f["C"] / f["C"].shift()
    step = (ratio - 1.0).where((ratio >= JUMP[0]) & (ratio <= JUMP[1]))
    own = step.sub(step.mean(axis=1), axis=0)
    usual = own.shift().rolling(USUAL, min_periods=USUAL).std()
    size = own / usual.where(usual > 0)
    size = size.where(size.notna().sum(axis=1) >= MIN_STOCKS)
    return {"step": step, "own": own.where(size.notna()), "size": size, "heavy": f["V"] / f["V"].shift().rolling(VOLUME, min_periods=VOLUME).mean()}


def _sides(up: Frame, down: Frame) -> Frame:
    """1 where up, -1 where down, 0 else."""
    return up.astype(int) - down.astype(int)


def _grown(step: Frame, sessions: int) -> Frame:
    """The return over the last `sessions`; blank when one of them is."""
    return np.exp(np.log1p(step).rolling(sessions, min_periods=sessions).sum()) - 1.0


def sector(m: Mapping[str, Frame], industry: Mapping[str, str]) -> Frame:
    """The two best and the two worst industries of the last five sessions."""
    week = _grown(m["step"], HELD).where(m["size"].notna())
    groups = pd.Series({s: industry.get(s) for s in week.columns}, dtype=object)
    by = week.T.groupby(groups, sort=True)
    mean = by.mean().T.where(by.count().T >= MIN_GROUP)
    mean = mean.where(mean.notna().sum(axis=1) >= MIN_GROUP)
    best, worst = mean.rank(axis=1, ascending=False, method="first") <= 2, mean.rank(axis=1, ascending=True, method="first") <= 2
    spread = {name: pd.DataFrame({s: flag[g] if g in flag else False for s, g in groups.items()}, index=week.index) for name, flag in (("up", best), ("down", worst))}
    return _sides(spread["up"] & week.notna(), spread["down"] & week.notna())


def guesses(f: Mapping[str, Frame], industry: Mapping[str, str], *, announced: Frame | None = None, delivery: Frame | None = None, interest: Frame | None = None) -> dict[str, Frame]:
    """{reason: 1 UP, -1 DOWN, 0 nothing} by session and stock. `announced`: True on the first session that could react to results; `delivery`: share delivered; `interest`: change of futures open interest in the session, blank over an expiry. A reason without its data is left out."""
    m = moves(f)
    size, heavy = m["size"], m["heavy"]
    past = _grown(m["step"], LONG - SKIP).shift(SKIP).where(size.notna())
    rank = past.rank(axis=1, pct=True)
    out = {
        "sector": sector(m, industry),
        "news": _sides(size >= 3, size <= -3),
        "money": _sides((size >= 1) & (heavy >= 2), (size <= -1) & (heavy >= 2)),
        "noise": _sides((size <= -2) & (heavy < 1.2), (size >= 2) & (heavy < 1.2)),
        "trend": _sides(rank > 0.8, rank <= 0.2),
    }
    votes = sum(out[v] for v in VOTERS)
    out["together"] = _sides(votes >= 2, votes <= -2)

    def like(x: Frame) -> Frame:
        """On the same sessions and stocks."""
        return x.reindex(index=size.index, columns=size.columns)
    if announced is not None:
        told = like(announced).eq(True)
        out["results"] = _sides(told & (size >= 1), told & (size <= -1))
    if delivery is not None:
        share = like(delivery)
        kept = share >= 1.5 * share.shift().rolling(VOLUME, min_periods=VOLUME).mean()
        out["delivery"] = _sides(kept & (size >= 0.5), kept & (size <= -0.5))
    if interest is not None:
        built = like(interest) >= 0.05
        out["futures"] = _sides(built & (size > 0), built & (size < 0))
    coin = pd.DataFrame([[1 if _seed(d.date(), "side", s) % 2 else -1 for s in size.columns] for d in size.index], index=size.index, columns=size.columns)
    out["coin"] = coin.where(size.notna(), 0).astype(int)
    return out


def outcome(f: Mapping[str, Frame], held: int) -> Frame:
    """What the stock did more than the average usable stock, in %, from the next open to the close `held` sessions on. Blank when a price is missing or the stock jumps on the way."""
    m = moves(f)
    jump = m["step"].isna().rolling(held, min_periods=held).sum().shift(-held)
    raw = (f["C"].shift(-held) / f["O"].shift(-1) - 1.0) * 100.0
    raw = raw.where(jump.eq(0) & m["size"].notna())
    return raw.sub(raw.mean(axis=1), axis=0)


def scored(side: Frame, more: Frame) -> Frame:
    """Each guess's result (blank without a guess or an outcome)."""
    side = side.reindex(index=more.index, columns=more.columns)
    return (side * more).where(side.ne(0) & side.notna())


def judge(result: Frame, least: int) -> dict[str, Any]:
    """The registered questions on one reason's guesses."""
    count = result.notna().sum(axis=1)
    daily = result.mean(axis=1)[count >= least]
    return verdict(daily.to_numpy(), int(count[daily.index].sum()), MIN_DAYS)


def verdict(x: np.ndarray, guessed: int, enough: int) -> dict[str, Any]:
    """RIGHT, PAYS, WRONG WAY or NOT SHOWN on the results of `enough` days or more."""
    found = {"days": len(x), "guesses": guessed}
    if len(x) < enough:
        return found | {"status": "TOO FEW DAYS"}
    low, high = rl.interval(x, BLOCKS, SEED)
    status = "PAYS" if low > COST_PCT else "RIGHT" if low > 0 else "WRONG WAY" if high < 0 else "NOT SHOWN"
    return found | {"status": status, "mean": float(x.mean()), "low": low, "high": high, "after_cost": float(x.mean()) - COST_PCT}


def share_right(result: Frame) -> float | None:
    """The share of guesses that were right."""
    x = result.to_numpy().ravel()
    x = x[np.isfinite(x)]
    return float((x > 0).mean()) if len(x) else None


def least(name: str) -> int:
    """How many guesses make a day count."""
    return 1 if name == "results" else MIN_GUESSES


def look(f: Mapping[str, Frame], said: Mapping[str, Frame], names: Sequence[str], first: dt.date, last: dt.date) -> dict[str, dict[str, Any]]:
    """One registered look: guesses made from `first` to `last`."""
    ends = {h: outcome(f, h) for h in (HELD, *ALSO)}
    out = {}
    for name in names:
        results = {h: scored(said[name], more).loc[str(first):str(last)] for h, more in ends.items()}
        out[name] = judge(results[HELD], least(name)) | {f"right_{h}": share_right(r) for h, r in results.items()} | {f"mean_{h}": _mean(results[h]) for h in ALSO}
    return out


def _mean(result: Frame) -> float | None:
    """The mean of the daily means."""
    daily = result.mean(axis=1).dropna()
    return float(daily.mean()) if len(daily) else None


def reacting(announced: Mapping[str, Sequence[dt.datetime]], sessions: pd.DatetimeIndex) -> Frame:
    """True on the first session that could react: a filing before 15:00 IST belongs to that day, a later one to the next session."""
    from fundamentals_view import IST
    out = pd.DataFrame(False, index=sessions, columns=sorted(announced))
    for name, times in announced.items():
        for at in times:
            here = at.astimezone(IST)
            day = pd.Timestamp(here.date()) + pd.Timedelta(days=int(here.time() >= dt.time(15, 0)))
            n = sessions.searchsorted(day)
            if sessions[0] <= day and n < len(sessions):
                out.loc[sessions[n], name] = True
    return out


def told(repo: Any) -> dict[str, list[dt.datetime]]:
    """{stock: when each quarter's results were filed}, without corrections filed long after the quarter."""
    from fundamentals_view import ANNOUNCED_DAYS, ANNOUNCED_SQL, IST
    out: dict[str, list[dt.datetime]] = {}
    with repo.connect() as conn:
        rows = conn.execute(ANNOUNCED_SQL).fetchall()
    for name, quarter, at in rows:
        if (at.astimezone(IST).date() - quarter).days <= ANNOUNCED_DAYS:
            out.setdefault(name, []).append(at)
    return out


def exchange_frames(delivery: Sequence[tuple], chain: Sequence[tuple], sessions: pd.DatetimeIndex) -> tuple[Frame, Frame]:
    """(share delivered, change of the stock's whole futures open interest since the session before, blank when the nearest expiry changed or that session's file is missing) from the stored exchange rows."""
    def wide(rows: Sequence[tuple[Any, str, Any]]) -> Frame:
        """One row a session, one column a stock."""
        table = pd.DataFrame(rows, columns=["d", "s", "v"])
        table = table.assign(d=pd.to_datetime(table["d"])).drop_duplicates(["d", "s"], keep="last").pivot(index="d", columns="s", values="v")
        return table.reindex(sessions)
    share = wide([(d, s, float(v)) for d, s, v, _ in delivery if v is not None])
    kept = [(d, s, x) for d, s, _, x in chain if x and x.get("future_oi")]
    held, expiry = wide([(d, s, float(x["future_oi"])) for d, s, x in kept]), wide([(d, s, str(x.get("future_expiry"))) for d, s, x in kept])
    return share, (held / held.shift() - 1.0).where(expiry.eq(expiry.shift()))          # a missing day equals nothing


def day_row(said: Mapping[str, Frame], when: pd.Timestamp) -> list[dict[str, Any]]:
    """What is stored of a session: the names each reason calls up and down (the coin only as a count: its sides are fixed by its rule)."""
    rows = []
    for name in (*FORWARD, "coin"):
        if name not in said:
            continue
        line = said[name].loc[when]
        up, down = sorted(line.index[line > 0]), sorted(line.index[line < 0])
        rows.append({"reason": name, "up": up, "down": down} if name != "coin" else {"reason": name, "up": len(up), "down": len(down)})
    return rows


def score_row(f: Mapping[str, Frame], members: Sequence[Mapping[str, Any]], when: pd.Timestamp) -> dict[str, Any]:
    """The result of the guesses stored for `when`: per reason how many, how many right and their mean, in %."""
    more = outcome(f, HELD).loc[when]
    out = {}
    for r in members:
        if "reason" not in r or r["reason"] == "coin":
            continue
        got = pd.concat([more.reindex(r["up"]), -more.reindex(r["down"])]).dropna()
        out[r["reason"]] = {"guesses": len(got), "right": int((got > 0).sum()), "mean": round(float(got.mean()), 4) if len(got) else None}
    return {"scored": str(when.date()), "of": out}


def run_day(repo: Any, bars: Mapping[str, Frame], wanted: int, industry: Mapping[str, str], announced: Mapping[str, Sequence[dt.datetime]], clock: Callable[[], dt.datetime]) -> str:
    """Store the last closed session's guesses. The time counts when everything is read and worked out. Returns what happened: STORED, ALREADY STORED or TOO LATE; RuntimeError when too few stocks were read."""
    f = frames(bars)
    when = f["C"].index[-1]
    fresh = int(f["C"].iloc[-1].notna().sum())
    if fresh < MIN_SHARE * wanted:
        raise RuntimeError(f"only {fresh} of {wanted} stocks have the last session")
    since = (when - pd.Timedelta(days=60)).date()
    with repo.connect() as conn:
        rows = [conn.execute(FACTS_SQL, (kind, since)).fetchall() for kind in ("delivery", "fo_chain")]
        stored = {pd.Timestamp(d): m for d, m in conn.execute(STORED_SQL, (LANE, VERSION)).fetchall()}
    share, interest = exchange_frames(*rows, f["C"].index)
    said = guesses(f, industry, announced=reacting(announced, f["C"].index), delivery=share if share.loc[when].notna().any() else None, interest=interest if interest.loc[when].notna().any() else None)
    members = day_row(said, when)
    done = {str(r["scored"]) for m in stored.values() for r in m if "scored" in r}
    for day in sorted(d for d in stored if d in f["C"].index[:-HELD] and str(d.date()) not in done):          # normally one; more after a missed run
        members.append(score_row(f, stored[day], day))
    now = clock()
    if not rl.in_time(when.date(), now):
        return "TOO LATE"
    with repo.connect() as conn:
        with conn.cursor() as cur:
            cur.execute(rl.INSERT_SQL, (LANE, VERSION, when.date(), json.dumps(members), json.dumps([fresh, wanted]), now))
            new = cur.rowcount
        conn.commit()
    return "STORED" if new else "ALREADY STORED"


def forward(days: Sequence[tuple[dt.date, Sequence[Mapping[str, Any]]]]) -> dict[str, dict[str, Any]]:
    """Per reason, from the stored days: how many scored days count (guesses from START on), and once there are LOOK of them the registered verdict on exactly the first LOOK, with the guesses and right ones of those same days. Before that no average."""
    scores = sorted((r for _, members in days for r in members if "scored" in r and r["scored"] >= str(START)), key=lambda r: r["scored"])
    out: dict[str, dict[str, Any]] = {}
    for name in FORWARD:
        mine = [s for r in scores if (s := r["of"].get(name)) and s["guesses"] >= least(name)][:LOOK]
        found = verdict(np.asarray([s["mean"] for s in mine], dtype=float), sum(s["guesses"] for s in mine), LOOK)
        out[name] = found | {"right": sum(s["right"] for s in mine)} | ({"status": "COUNTING"} if found["status"] == "TOO FEW DAYS" else {})
    return out


def read_all(keys: Mapping[str, str], load: Callable[[str], Frame], pause: float = 1.0) -> dict[str, Frame]:
    """Each stock's daily bars, one request a second; a stock that cannot be read is left out, a rejected token ends the run."""
    out = {}
    for n, (name, key) in enumerate(keys.items(), 1):
        time.sleep(pause)
        try:
            bars = load(key)
        except PermissionError:
            raise
        except Exception as exc:
            log.warning("one stock was not read (%s)", type(exc).__name__)
            continue
        if len(bars):
            out[name] = bars
        if n % 50 == 0:
            log.info("%s of %s stocks", n, len(keys))
    return out


def study(bars: Mapping[str, Frame], industry: Mapping[str, str], announced: Mapping[str, Sequence[dt.datetime]], confirm: Sequence[str] = ()) -> dict[str, Any]:
    """The first look (and the one of `results`), or with `confirm` the years kept aside for those reasons alone; RuntimeError, before those years are looked at, when one of them was not RIGHT in the first look."""
    f = frames(bars)
    said = guesses(f, industry, announced=reacting(announced, f["C"].index))
    out: dict[str, Any] = {"version": VERSION, "stocks": len(bars)}
    if confirm:
        before = look(f, said, confirm, *FIRST)
        if any(r["status"] not in ("RIGHT", "PAYS") for r in before.values()):
            raise RuntimeError("only a reason that was RIGHT in the first look may read the years kept aside")
        return out | {"period": f"{ASIDE[0]} to {ASIDE[1]}", "look": look(f, said, [*confirm, "coin"], *ASIDE)}
    return out | {"period": f"{FIRST[0]} to {FIRST[1]}", "look": look(f, said, [*JUDGED, "coin"], *FIRST), "results_period": f"{RESULTS[0]} to {RESULTS[1]}", "results": look(f, said, ["results"], *RESULTS)["results"]}


def main(argv: Sequence[str] | None = None) -> int:
    """CLI. Needs DATABASE_URL and UPSTOX_ANALYTICS_TOKEN."""
    parser = argparse.ArgumentParser(description=__doc__)
    which = parser.add_mutually_exclusive_group()
    which.add_argument("--study", action="store_true", help="the first look: once")
    which.add_argument("--confirm", default="", help="the years kept aside, once, for these reasons (comma-separated), only after RIGHT or PAYS")
    args = parser.parse_args(argv)
    confirm = [n for n in args.confirm.split(",") if n]
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if not set(confirm) <= set(JUDGED):
        log.error("only judged reasons can be confirmed")
        return 2
    url, token = os.environ.get("DATABASE_URL", ""), os.environ.get("UPSTOX_ANALYTICS_TOKEN", "").strip()
    if not (url and token):
        log.error("DATABASE_URL and UPSTOX_ANALYTICS_TOKEN are required")
        return 2
    import alert_rule_study as past
    import fundamental_load as fl
    import intraday_view as iv
    import nse_industry
    from momentum_paper import upstox_loader
    try:
        repo, now = fl.Db(url), dt.datetime.now(iv.IST)
        if not (args.study or confirm) and not rl.in_time(now.date() - dt.timedelta(days=1), now):
            log.info("TOO LATE")          # the provider's daily bars end before today: nothing left to guess for
            return 0
        keys, names, looks = past.stock_keys(repo, now.date()), nse_industry.members(), args.study or bool(confirm)
        days = (now.date() - FIRST[0]).days + HISTORY_DAYS if looks else HISTORY_DAYS
        bars = read_all(keys, upstox_loader(token, today=now.date(), days=days))
        industry, announced = {s: names[s]["industry"] for s in keys}, told(repo)
        if looks:
            if len(bars) < MIN_SHARE * len(keys):
                raise RuntimeError(f"only {len(bars)} of {len(keys)} stocks were read")
            print(json.dumps(study(bars, industry, announced, confirm), sort_keys=True))
            return 0
        log.info("%s", run_day(repo, bars, len(keys), industry, announced, lambda: dt.datetime.now(iv.IST)))
    except Exception as exc:          # a driver's text could carry the address
        log.error("broke off: %s", exc if type(exc) is RuntimeError else type(exc).__name__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
