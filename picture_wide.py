"""PREREG33: the picture "4 hours, 1 hour, 15 minutes" on every F&O stock, because 100 stocks gave too few trades in some months (PREREG29). Rules fixed in PREREG33_PICTURE_ON_ALL_FNO_STOCKS_2026-12-29.md.

`--check`: how many stocks and trades in three months, no result. `--study`: the registered look, once. Needs DATABASE_URL and UPSTOX_ANALYTICS_TOKEN; minutes are read (GET), never stored or printed; no order.
Failure model (written before the code):
- The rule must be the one of PREREG29 to the letter: everything is taken from `picture_lab`, nothing is written anew.
- More stocks were smaller ones: their real cost is higher than the one counted, so a "no" is safe and a "yes" only a candidate.
- One stock or one candle can carry a result: `critic` asks for both.
- The other picture is worked out on the way by the shared program: its trades are thrown away unread."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import pandas as pd

import alert_rule_study as past
import buy_hour as bh
import critic
import picture_lab as pl
import ranked_lists as rl
import test_lab as tl

log = logging.getLogger("picture_wide")
VERSION, LEVEL, DRAWS, LEAST_A_MONTH, LEAST_STOCKS = "prereg33-v1", 0.05 / 2**13, 400_000, 10, 150
RULE = pl.RULES[1]
Read = Callable[[str, dt.date, dt.date], "pd.DataFrame | None"]


def gather(keys: Mapping[str, str], read: Read, first: dt.date, last: dt.date) -> tuple[pd.DataFrame, dict[str, int]]:
    """(the picture's trades with their stock, counts), one stock after the other."""
    rows, count = [], {"stocks": 0, "sessions": 0, "left_out": 0, "months": 0, "unread": 0}
    for n, (name, key) in enumerate(keys.items(), 1):
        trades, _, one = pl.gather({name: key}, read, first, last)
        rows += [{**t, "stock": name} for t in trades[RULE]]
        count = {k: v + one[k] for k, v in count.items()}
        if n % 10 == 0:
            log.info("%s of %s stocks", n, len(keys))
    return pd.DataFrame(rows, columns=["when", "side", "made", "later", "lot", "stock"]), count


def by_month(trades: pd.DataFrame, what: str = "made") -> pd.DataFrame:
    """Mean and number of the trades of each month, all months of the period."""
    months = pd.PeriodIndex(pd.to_datetime(trades["when"]), freq="M")
    return trades[what].astype(float).groupby(months).agg(["mean", "size"]).reindex(pd.period_range(pl.FIRST, pl.LAST, freq="M"))


def look(trades: pd.DataFrame) -> dict[str, Any]:
    """The registered look."""
    month = by_month(trades)
    fewest = int(month["size"].fillna(0).min())
    if fewest < LEAST_A_MONTH:
        return {"status": "TOO FEW", "trades": len(trades), "fewest_a_month": fewest}
    x = month["mean"] - pl.COST
    best = trades.groupby("stock")["made"].sum().idxmax()
    second = critic.review(x, {"one candle later": by_month(trades, "later")["mean"] - pl.COST, "twice the cost": x - pl.COST, "without its best stock": by_month(trades[trades["stock"] != best])["mean"] - pl.COST})
    table, early = x.to_numpy()[:, None], x.index <= pd.Period(pl.HALF)
    luck, halves = float(tl.chance_of_luck(table, DRAWS)[0]), [float(x[early].mean()), float(x[~early].mean())]
    good = luck <= LEVEL and min(halves) > 0 and second["holds"]
    mean = lambda s: round(float(s.dropna().astype(float).mean()), 4)
    return {"status": "CANDIDATE" if good else "NOT SHOWN", "month_after_cost": round(float(x.mean()), 4), "t": round(float(tl.t_of(table)[0]), 2), "chance_of_luck": round(luck, 6), "halves": [round(h, 4) for h in halves], "critic": critic.shown(second),
            "described": {"trades": len(trades), "stocks": int(trades["stock"].nunique()), "fewest_a_month": fewest, "a_trade_before_cost": mean(trades["made"]), "one_candle_later": mean(trades["later"]), "side_by_lot": mean(trades["lot"]),
                          "gain_after_cost_pct": round(float((trades["made"] > pl.COST).mean() * 100), 1), "bought": mean(trades["made"][trades["side"] > 0]), "sold": mean(trades["made"][trades["side"] < 0])}}


def main(argv: Sequence[str] | None = None) -> int:
    """CLI; see the top of the file."""
    parser = argparse.ArgumentParser(description=__doc__)
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--check", action="store_true", help="how many stocks and trades, no result")
    which.add_argument("--study", action="store_true", help="the registered look: once")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    url, token = os.environ.get("DATABASE_URL", ""), os.environ.get("UPSTOX_ANALYTICS_TOKEN", "").strip()
    if not (url and token):
        log.error("DATABASE_URL and UPSTOX_ANALYTICS_TOKEN are required")
        return 2
    import fundamental_load as fl
    import requests
    try:
        repo, today = fl.Db(url), dt.datetime.now(rl.ed.IST).date()
        keys = past.stock_keys(repo, today)
        names = sorted(s for s in bh.usual_value(repo, today) if s in keys)
        if len(names) < LEAST_STOCKS:
            raise RuntimeError(f"only {len(names)} stocks have a usual traded value")
        trades, count = gather({s: keys[s] for s in names}, lambda key, a, b: past.fetch(token, key, a, b, get=requests.get), pl.CHECK_FROM if args.check else pl.FIRST, pl.LAST)
        said: dict[str, Any] = {"version": VERSION, **count}
        if args.check:
            said["trades"] = len(trades)
        elif count["unread"] > past.MAX_UNREAD * count["months"]:
            said["status"] = "NO VERDICT"
        else:
            said["look"] = look(trades)
        print(json.dumps(said, sort_keys=True))
    except Exception as exc:          # a driver's text could carry the address
        log.error("broke off: %s", exc if type(exc) is RuntimeError else type(exc).__name__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
