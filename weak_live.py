"""PREREG23, "not today": every evening the ten large stocks PREREG20's frozen trees expect to be weakest the next day. Rules fixed in PREREG23_NOT_TODAY_2026-12-27.md.

`--learn`: the trees, once, from the open years (needs the two stores of the test lab); printed as text, kept in weak_trees.json. `--same`: are the ten the same from a year and a half of files as from all years, and how much does the judged figure swing? No result. No option: tonight's list, stored once. `--look`: the registered look, once, 26 to 30 June 2027.
Reads the exchange's public files (GET); writes one row an evening into quant_app.ranked_lists (insert-only). No order, no advice.
Failure model (written before the code):
- A list written after the next session began would know its prices: `ranked_lists.in_time`, looked at when it is written.
- A price file that is there while the delivery file is not yet: half of the signals would be blank and the ten others. Refused, a later run tries again.
- The kept files of the running quarter would be stale tomorrow, and half a quarter for ever once it ended: only finished quarters are kept.
- Signals in another order than learnt would give any ten: the names are kept with the trees and compared.
- Another library version could read the trees differently: they are plain numbers, walked here, and compared with the library when they are learnt.
- The outcome must not be seen early: only `--look` reads prices of a session after its list, and it refuses before LOOK_FROM.
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import gzip
import json
import logging
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

import exchange_daily as ed
import month_live as live
import month_model as mm
import nse_fundamental_load as nse
import option_range as om
import ranked_lists as rl
import results_hold as rh
import test_lab as lab
import weak_ten
from swing_setups import closed_day

log = logging.getLogger("weak_live")

LANE, VERSION = "models", "prereg23-v1"
TREES = Path(__file__).with_name("weak_trees.json")
LEARN_UNTIL = pd.Timestamp("2025-02-01")
STATES = ("above its mean", "calm", "after a fall", "after a rise")
OPTION_SESSIONS, LEAST_OPTIONS, LEAST_DELIVERED = 8, 50, 0.5
LAST_SESSION, LOOK_FROM, LOOK_UNTIL = dt.date(2027, 6, 25), dt.date(2027, 6, 26), dt.date(2027, 6, 30)
LEAST_TEN, LEAST_OTHERS, LEAST_SESSIONS = 8, 70, 90
BLOCKS, SEED, POINTS = (5, 10, 20), 20270626, (1.25, 98.75)
STORED_SQL = "SELECT list_date, members, universe FROM quant_app.ranked_lists WHERE lane = %s AND version = %s ORDER BY list_date"
Frame = pd.DataFrame


# ---------------------------------------------------------------- the trees
def inputs(step: Frame, t: Mapping[str, Frame], iv: Frame, everyone: Frame) -> tuple[np.ndarray, list[str]]:
    """(evenings x stocks x what the trees see, its names), as PREREG20 made it."""
    known, states = lab.signals(step, t, iv, everyone), lab.scenarios(step, everyone)
    parts = [lab.ranked(x, everyone) for x in known.values()] + [np.repeat(states[s].to_numpy(dtype=np.float32)[:, None], step.shape[1], axis=1) for s in STATES]
    return np.stack(parts, axis=2), [*known, *STATES]


def plain(model: Any, names: Sequence[str]) -> dict[str, Any]:
    """The library's trees as plain numbers: each node is [input, threshold, blank goes left, left, right] or, a leaf, [value]."""
    trees = [[[float(n["value"])] if n["is_leaf"] else [int(n["feature_idx"]), float(n["num_threshold"]), int(n["missing_go_to_left"]), int(n["left"]), int(n["right"])] for n in one.nodes] for (one,) in model._predictors]
    return {"version": VERSION, "inputs": list(names), "base": float(np.ravel(model._baseline_prediction)[0]), "trees": trees}


def predict(kept: Mapping[str, Any], x: np.ndarray) -> np.ndarray:
    """The score of each row of `x`."""
    out = np.full(len(x), float(kept["base"]))
    for i, row in enumerate(x):
        for tree in kept["trees"]:
            node = tree[0]
            while len(node) > 1:
                value = row[node[0]]
                node = tree[node[3] if (node[2] if np.isnan(value) else value <= node[1]) else node[4]]
            out[i] += node[0]
    return out


def learn(step: Frame, t: Mapping[str, Frame], inside: Frame, iv: Frame) -> dict[str, Any]:
    """The trees from every evening since the search began whose next session lies before LEARN_UNTIL."""
    everyone = lab.groups(t["value"], inside)["all"]
    x, names = inputs(step, t, iv, everyone)
    made = lab.Moves(step, t, everyone).held(0)
    use = everyone.to_numpy() & np.isfinite(made)
    order = pd.DataFrame(np.where(use, made, np.nan)).rank(axis=1, pct=True).to_numpy() - 0.5
    rows = slice(step.index.searchsorted(pd.Timestamp(lab.SEARCH[0])), step.index.searchsorted(LEARN_UNTIL) - 1)
    mine = use[rows]
    fitted = lab._tree_model(x[rows][mine], order[rows][mine])
    kept = plain(fitted.__self__, names)
    some = x[rows][mine][:: max(int(mine.sum()) // 2000, 1)]
    if not np.allclose(predict(kept, some), fitted(some), atol=1e-9):
        raise RuntimeError("the plain trees do not say what the library's say")
    return kept | {"cases": int(mine.sum()), "evenings": f"{step.index[rows][0].date()} to {step.index[rows][-1].date()}"}


def trees() -> dict[str, Any]:
    """The kept trees; RuntimeError when they are of another version."""
    kept = json.loads(TREES.read_text(encoding="utf-8"))
    if kept["version"] != VERSION:
        raise RuntimeError(f"{TREES.name} holds {kept['version']}")
    return kept


# ---------------------------------------------------------------- the evening
def choice(kept: Mapping[str, Any], step: Frame, t: Mapping[str, Frame], inside: Frame, iv: Frame) -> tuple[pd.Series, list[str]]:
    """(the scores of the ten, the weakest first; all large stocks) of the last evening. NoList when too few can be judged."""
    member = lab.groups(t["value"], inside)
    x, names = inputs(step, t, iv, member["all"])
    if names != kept["inputs"]:
        raise RuntimeError("the signals are not those the trees learnt from")
    large = member["large"].columns[member["large"].iloc[-1]]
    if len(large) < lab.LARGE:
        raise rl.NoList(f"only {len(large)} large stocks")
    at = step.columns.get_indexer(large)
    if (there := int(np.isfinite(x[-1, at, names.index("option_swings")]).sum())) < LEAST_OPTIONS:
        raise rl.NoList(f"an option figure for {there} of {len(large)} large stocks only")
    score = pd.Series(predict(kept, x[-1, at]), index=large)
    return score.sort_values(kind="stable").iloc[:lab.TEN], list(large)


def keep_whole_quarters(folder: Path, day: dt.date) -> None:
    """Take away the files of the running quarter and of quarters no run needs any more."""
    first, now = pd.Period(live.window(day), "Q"), pd.Period(day, "Q")
    for path in folder.glob("*.parquet"):
        if not first <= pd.Period(path.stem) < now:
            path.unlink()


def read(get: rh.Get, folder: Path, day: dt.date) -> tuple[dict[str, tuple[str, str]], dict[str, Frame], Frame, Frame, Frame]:
    """({company: its symbol and share code of that day}, prices, returns, the stocks of each month, option figures of the last sessions) up to `day`."""
    folder.mkdir(parents=True, exist_ok=True)
    keep_whole_quarters(folder, day)
    first, last_of_month = live.window(day), live.next_session(day).month != day.month
    if mm.day_rows(get, day) is None:
        raise rl.NoList(f"the exchange's file of {day} is not there yet")
    mm.collect(get, folder, first, day)
    companies, t, step, inside, _ = mm.ready(get, folder, (first, day), pd.Timestamp(day) if last_of_month else None)
    if step.index[-1] != pd.Timestamp(day):
        raise rl.NoList(f"the files end on {step.index[-1].date()}")
    now = inside.columns[inside.iloc[-1]]
    if (delivered := float(t["share"].iloc[-1].reindex(now).notna().mean())) < LEAST_DELIVERED:
        raise rl.NoList(f"the delivery file of {day} covers {delivered:.0%} of the stocks")
    rows = pd.read_parquet(folder / f"{pd.Period(day, 'Q')}.parquet")
    rows = rows[rows["day"] == pd.Timestamp(day)]          # not `companies.by_symbol`: a company back under an older symbol would be shown under the one between
    called = {companies.by_code[code]: (symbol, code) for symbol, code in zip(rows["symbol"], rows["isin"])}
    return called, t, step, inside, options(get, companies, [d.date() for d in step.index[-OPTION_SESSIONS:]], step.columns)


def options(get: rh.Get, companies: mm.Companies, days: Sequence[dt.date], columns: pd.Index) -> Frame:
    """The option figure of each stock on these days, as PREREG19 and 20 made it."""
    out = pd.DataFrame(np.nan, index=pd.DatetimeIndex(days), columns=columns)
    for day in days:
        if (rows := om._rows(get, day)) is None:
            raise rl.NoList(f"the exchange's F&O file of {day} is not there yet")
        for r in om.day_figures(rows, day):
            if (company := companies.find({"day": str(day), "symbol": r["symbol"]})) in columns:
                out.loc[pd.Timestamp(day), company] = r["iv"]
    return out


def rows_of(ten: pd.Series, large: Sequence[str], called: Mapping[str, tuple[str, str]]) -> tuple[list[dict[str, Any]], list[list[str]]]:
    """(the ten as stored, all large stocks as [symbol, share code])."""
    return ([{"symbol": called[c][0], "side": "weak", "rank": n, "score": round(float(s), 6)} for n, (c, s) in enumerate(ten.items(), 1)], sorted(list(called[c]) for c in large))


def tonight(repo: Any, get: rh.Get, folder: Path, day: dt.date, clock: Any, dry: bool = False) -> dict[str, Any]:
    """Make the list of `day` and store it. `dry`: counts only. The log never holds a name: the repository is public and the list unproven."""
    try:
        called, t, step, inside, iv = read(get, folder, day)
        ten, large = choice(trees(), step, t, inside, iv)
    finally:
        keep_whole_quarters(folder, day)
    members, universe = rows_of(ten, large, called)
    out = {"day": day.isoformat(), "large": len(large), "ten": len(members), "with_option": int(iv.iloc[-1].reindex(large).notna().sum()), "stored": False}
    if not dry:
        if not rl.in_time(day, written := clock()):
            raise rl.NoList(f"too late for {day}: the next session may have begun")
        with repo.connect() as conn, conn.cursor() as cur:
            cur.execute(rl.INSERT_SQL, (LANE, VERSION, day, json.dumps(members), json.dumps(universe), written))
            out["stored"] = cur.rowcount > 0
            conn.commit()
    return out


def lists(repo: Any) -> list[tuple[dt.date, list[dict[str, Any]], list[list[str]]]]:
    """Every stored list, oldest first."""
    with repo.connect() as conn, conn.cursor() as cur:
        cur.execute(STORED_SQL, (LANE, VERSION))
        return [tuple(r) for r in cur.fetchall()]


def same(step: Frame, t: Mapping[str, Frame], inside: Frame, iv: Frame, evenings: int = 5) -> dict[str, Any]:
    """On the last evenings of the open years that have option figures: are the ten from a year and a half of prices those from all prices? Counts only."""
    kept, alike = trees(), []
    until = step.index.searchsorted(min(iv.dropna(how="all").index[-1], LEARN_UNTIL - pd.Timedelta(days=1)), side="right")
    for end in range(until - evenings, until):
        day = step.index[end]
        cut = lambda x, first, day=day: x.loc[first:day]
        found = [set(choice(kept, cut(step, first), {k: cut(v, first) for k, v in t.items()}, cut(inside, first), cut(iv, day - pd.Timedelta(days=16) if first is not None else None))[0].index) for first in (None, pd.Timestamp(live.window(day.date())))]
        alike.append(len(found[0] & found[1]))
    return {"evenings": evenings, "of_ten_the_same": alike}


def spread(step: Frame, t: Mapping[str, Frame], inside: Frame, iv: Frame, first: str = "2022-01-01") -> dict[str, float]:
    """How much the judged figure swings from session to session (from the opening to the closing price, open years), to know what a count of so many sessions can find. Its mean is not worked out."""
    member = lab.groups(t["value"], inside)
    x, _ = inputs(step, t, iv, member["all"])
    made, large = lab.Moves(step, t, member["all"]).held(0), member["large"].to_numpy()
    scores = np.full(large.shape, np.nan)
    rows = np.zeros_like(large)
    rows[step.index.searchsorted(pd.Timestamp(first)):step.index.searchsorted(LEARN_UNTIL) - 1] = True
    scores[large & rows] = predict(trees(), x[large & rows])
    ten = lab.choose(scores, large, highest=False)
    share = lambda who: np.where(who & np.isfinite(made), made < 0, 0.0).sum(axis=1) / np.maximum((who & np.isfinite(made)).sum(axis=1), 1)
    figure = 100.0 * (share(ten) - share(large & ~ten))[ten.any(axis=1)]
    return {"sessions": len(figure), "swing": round(float(figure.std(ddof=1)), 2), "swing_of_ten_session_means": round(float(np.std([b.mean() for b in np.array_split(figure, len(figure) // 10)], ddof=1)), 2)}


# ---------------------------------------------------------------- the look
def judge(stored: Sequence[tuple[dt.date, list[dict[str, Any]], list[list[str]]]], sold: Frame, back: Frame) -> dict[str, Any]:
    """The registered look on every list whose session is over. `sold`, `back`: the opening prices of the 09:20 and 15:15 bars, one row a session, one column a share code."""
    move, rows = back / sold - 1.0, []
    for day, members, universe in stored:
        session = pd.Timestamp(live.next_session(day))
        if session.date() > LAST_SESSION or session not in move.index:
            continue
        code = dict(universe)
        ten = [code[m["symbol"]] for m in members]
        mine, others = (move.loc[session].reindex(x).dropna() for x in (ten, [c for c in code.values() if c not in ten]))
        if len(mine) >= LEAST_TEN and len(others) >= LEAST_OTHERS:
            rows.append((session, 100.0 * float((mine < 0).mean()), 100.0 * float((others < 0).mean()), 100.0 * float(mine.mean()), 100.0 * float(others.mean())))
    seen = pd.DataFrame(rows, columns=["session", "ten_fell", "others_fell", "ten_moved", "others_moved"]).set_index("session")
    out: dict[str, Any] = {"version": VERSION, "lists": len(stored), "sessions": len(seen)}
    if len(seen) < LEAST_SESSIONS:
        return out | {"status": "NO VERDICT"}
    x = seen["ten_fell"] - seen["others_fell"]
    low, _ = rl.interval(x.to_numpy(), BLOCKS, SEED, POINTS)
    return out | {"status": "PASSED" if low > 0 else "NOT SHOWN", "points": float(x.mean()), "low": low, "described": {**{k: float(v) for k, v in seen.mean().items()}, "months": {str(m): float(v) for m, v in x.groupby(x.index.to_period("M")).mean().items()}}}


def look(repo: Any, token: str, today: dt.date) -> dict[str, Any]:
    """Read the lists and the minute bars and judge. RuntimeError outside the registered days."""
    import requests
    if not LOOK_FROM <= today <= LOOK_UNTIL:
        raise RuntimeError(f"the look is from {LOOK_FROM} to {LOOK_UNTIL}, once")
    stored = lists(repo)
    sessions = pd.DatetimeIndex(sorted({pd.Timestamp(d) for day, _, _ in stored if (d := live.next_session(day)) <= LAST_SESSION}))
    if sessions.empty:
        return judge([], Frame(), Frame())
    codes = sorted({code for _, _, universe in stored for _, code in universe})
    bars = weak_ten.prices(weak_ten.reader(token, requests.get), {c: [f"NSE_EQ|{c}"] for c in codes}, sessions)
    return judge(stored, bars[weak_ten.SOLD], bars[weak_ten.BACK])


def last_session(local: dt.datetime) -> dt.date:
    """The newest session whose files can be there: today from 18:00 on, else an earlier day."""
    day = local.date() if local.time() >= dt.time(18) else local.date() - dt.timedelta(days=1)
    while day.weekday() > 4 or closed_day(day):
        day -= dt.timedelta(days=1)
    return day


def main(argv: Sequence[str] | None = None) -> int:
    """CLI; see the top of the file. A real evening and the look need DATABASE_URL, the look UPSTOX_ANALYTICS_TOKEN too."""
    import exchange_probe as ep
    import fundamental_load as fl
    parser = argparse.ArgumentParser(description=__doc__)
    which = parser.add_mutually_exclusive_group()
    for name, words in (("learn", "the trees, once"), ("same", "live against all years, no result"), ("look", "the registered look, once"), ("dry-run", "tonight's list, counts only")):
        which.add_argument(f"--{name}", action="store_true", help=words)
    parser.add_argument("--folder", type=Path, default=Path("live_days"))
    parser.add_argument("--prices", type=Path, default=Path("old_days"))
    parser.add_argument("--options", type=Path, default=Path("old_options"))
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    url, token = os.environ.get("DATABASE_URL", ""), os.environ.get("UPSTOX_ANALYTICS_TOKEN", "").strip()
    old = args.learn or args.same
    if not (old or args.dry_run or url) or (args.look and not token):
        log.error("DATABASE_URL is required, for the look UPSTOX_ANALYTICS_TOKEN too")
        return 2
    clock = lambda: dt.datetime.now(dt.UTC)
    local = clock().astimezone(ed.IST)
    day = last_session(local)
    try:
        if args.look:
            out = look(fl.Db(url), token, local.date())
        elif old:
            companies, t, step, inside, _ = mm.ready(nse.make_get(ep.make_opener()), args.prices)
            iv = om.table(args.options, companies)[0].reindex(index=step.index, columns=step.columns)
            out = same(step, t, inside, iv) | spread(step, t, inside, iv) if args.same else learn(step, t, inside, iv)
            if args.learn:
                packed = base64.b64encode(gzip.compress(json.dumps(out, separators=(",", ":")).encode(), mtime=0)).decode()
                for start in range(0, len(packed), 8000):
                    print("TREES " + packed[start:start + 8000])
                out = {k: v for k, v in out.items() if k != "trees"} | {"trees": len(out["trees"])}
        else:
            repo = None if args.dry_run else fl.Db(url)
            if repo is not None and any(d >= day for d, _, _ in lists(repo)):
                log.info("the list of %s is stored", day)
                return 0
            out = tonight(repo, nse.make_get(ep.make_opener()), args.folder, day, clock, args.dry_run)
    except rl.NoList as exc:
        log.warning("no list this run: %s", exc)
        return 0 if local.date() == day else 1          # in the evening a later run may still make it
    except (RuntimeError, nse.NseBlocked, ed.FactError) as exc:
        log.error("broke off: %s", exc)
        return 1
    print(json.dumps(out, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
