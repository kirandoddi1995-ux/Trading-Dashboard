"""PREREG30: does Kronos, an AI model that has read 12 billion candles, know which large Indian stocks go up during the next day? Rules fixed in PREREG30_KRONOS_2026-12-29.md.

`--check`: what the data is like, whether our quick way of asking the model answers as the authors' own program does, and how long the look would take; no result. `--study`: the registered look, once. Two steps, so that the borrowed program never runs beside a key: `--read FILE` reads the bars with the keys, the other two run without any.
Failure model (written before the code):
- The model has read the answers: its candles end in June 2024 (its paper, appendix D), so only sessions from July 2024 are asked. That they end there is the authors' word.
- The day to be forecast slips into the question: the model gets the CONTEXT sessions up to the evening and the next session's date; a test changes the future and wants the same question.
- A forecast that only says "what fell comes back" is no news: two such simple rankings are measured beside it, and it must beat both.
- Most of a day's move happens before anybody can buy: the result counts from the opening to the closing price.
- Drawing by lot: the seed is fixed by the evening, the mean of SAMPLES answers is taken, as the authors do.
- The log is public: counts and means only, no stock, no price; the file with the bars stays on the machine."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

import month_model as mm
import reason_guesses as rg
import test_lab as tl
import touch_model as tm

log = logging.getLogger("kronos_lab")
VERSION = "prereg30-v1"
MODEL, TOKENS = "NeoQuasar/Kronos-small", "NeoQuasar/Kronos-Tokenizer-base"
CONTEXT, SAMPLES, WARMTH, SURE, CLIP, BATCH = 256, 10, 0.6, 0.90, 5.0, 25          # T, top-p and N: the authors' own for return forecasts (their table 6)
ASKED, HALF, LEAST_STOCKS, LEAST_DAYS, TEN, COST = ("2024-07-01", "2025-02-27"), "2024-10-31", 60, 150, 10, 0.20
LEVEL, DRAWS, BLOCKS, SEED = 0.05 / 2**10, 400_000, (5, 10, 21), 20281230
FIELDS = ("Open", "High", "Low", "Close", "Volume")
Frame = pd.DataFrame
Ask = Callable[[np.ndarray, np.ndarray, np.ndarray, int], np.ndarray]


class Market:
    """The bars as arrays: one row a session, one column a stock."""

    def __init__(self, bars: Mapping[str, Frame]) -> None:
        """Splits the provider has put right stay as they are; a step outside `reason_guesses.JUMP` leaves the stock out for a year."""
        f = rg.frames(bars)
        value = f["C"] * f["V"]
        self.index = f["C"].index
        self.large = tl.groups(value, mm.members(f["C"], value, mm.rankings(self.index)))["large"].to_numpy()
        for short, name in (("H", "High"), ("L", "Low")):
            f[short] = pd.DataFrame({s: b[name].astype(float) for s, b in sorted(bars.items())}).reindex(self.index)
        self.x = np.stack([f[k].to_numpy(dtype=float) for k in "OHLCV"], axis=2)
        self.step = rg.moves(f)["step"].to_numpy(dtype=float)
        self.day = self.x[:, :, 3] / self.x[:, :, 0] - 1.0
        first, last = (pd.Timestamp(d) for d in ASKED)
        self.evenings = [n for n in range(CONTEXT, len(self.index) - 1) if first <= self.index[n + 1] <= last]

    def stocks(self, evening: int) -> np.ndarray:
        """Large stocks with every one of the CONTEXT sessions, that opened and closed on the next one."""
        window = slice(evening - CONTEXT + 1, evening + 1)
        return np.flatnonzero(self.large[evening] & np.isfinite(self.x[window]).all(axis=(0, 2)) & np.isfinite(self.step[window]).all(axis=0) & np.isfinite(self.day[evening + 1]) & np.isfinite(self.step[evening + 1]))

    def question(self, evening: int, mine: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """(stocks x sessions x open, high, low, close, volume, amount; the dates' figures; the next date's figures)."""
        x = self.x[evening - CONTEXT + 1:evening + 1][:, mine].transpose(1, 0, 2)
        amount = x[:, :, 4:5] * x[:, :, :4].mean(axis=2, keepdims=True)
        return np.concatenate([x, amount], axis=2), stamps(self.index[evening - CONTEXT + 1:evening + 1]), stamps(self.index[evening + 1:evening + 2])


def stamps(days: pd.DatetimeIndex) -> np.ndarray:
    """Minute, hour, weekday, day and month, in the authors' order."""
    return np.stack([days.minute, days.hour, days.weekday, days.day, days.month], axis=1).astype(np.float32)


def asker(model: Any, tokens: Any, torch: Any, pick: Callable[..., Any], *, samples: int = SAMPLES, one: bool = False) -> Ask:
    """The authors' `auto_regressive_inference` for one step ahead, but the long part of the work is done once for all samples of a stock. `one`: always the likeliest answer, to compare with theirs. Gives the forecast close over the last close - 1."""
    def ask(x: np.ndarray, known: np.ndarray, coming: np.ndarray, seed: int) -> np.ndarray:
        """One evening's stocks."""
        torch.manual_seed(seed)
        mean, spread = x.mean(axis=1, keepdims=True), x.std(axis=1, keepdims=True)
        scaled = np.clip((x - mean) / (spread + 1e-5), -CLIP, CLIP).astype(np.float32)
        choose = {"temperature": WARMTH, "top_k": 1 if one else 0, "top_p": SURE, "sample_logits": True}
        out = []
        with torch.no_grad():
            for at in range(0, len(x), BATCH):
                part = torch.from_numpy(scaled[at:at + BATCH])
                when = torch.from_numpy(known).unsqueeze(0).repeat(len(part), 1, 1)
                rough, fine = tokens.encode(part, half=True)
                likely, context = model.decode_s1(rough, fine, when)
                first = pick(likely[:, -1, :].repeat_interleave(samples, dim=0), **choose)
                second = pick(model.decode_s2(context.repeat_interleave(samples, dim=0), first)[:, -1, :], **choose)
                whole = [torch.cat([old.repeat_interleave(samples, dim=0), new], dim=1) for old, new in ((rough, first), (fine, second))]
                close = tokens.decode(whole, half=True)[:, -1, 3].reshape(-1, samples).mean(dim=1).numpy()
                out.append(close)
        close = np.concatenate(out) * (spread[:, 0, 3] + 1e-5) + mean[:, 0, 3]
        return close / x[:, -1, 3] - 1.0
    return ask


def ranks(x: np.ndarray, y: np.ndarray) -> float:
    """The rank correlation; 0 when one side does not move."""
    a, b = (pd.Series(v).rank().to_numpy() for v in (x, y))
    return float(np.corrcoef(a, b)[0, 1]) if a.std() > 0 and b.std() > 0 else 0.0


def days(market: Market, ask: Ask) -> Frame:
    """One line a session: the rank correlations and what the ten first and last did, in % against the average large stock, from open to close."""
    out = []
    for n, evening in enumerate(market.evenings, 1):
        mine = market.stocks(evening)
        if len(mine) < LEAST_STOCKS:
            continue
        said = ask(*market.question(evening, mine), SEED + evening)
        came, whole = 100.0 * market.day[evening + 1, mine], 100.0 * market.step[evening + 1, mine]
        week = np.log1p(market.step[evening - 4:evening + 1, mine]).sum(axis=0)
        order = np.argsort(said, kind="stable")
        low, high = order[:TEN], order[-TEN:]
        out.append({"when": market.index[evening + 1], "model": ranks(said, came), "yesterday": ranks(-market.step[evening, mine], came), "week": ranks(-week, came), "model_close_to_close": ranks(said, whole),
                    "first_ten": came[high].mean() - came.mean(), "last_ten": came[low].mean() - came.mean(), "first_ten_rose": 100.0 * (came[high] > 0).mean(), "last_ten_fell": 100.0 * (came[low] < 0).mean(),
                    "all_rose": 100.0 * (came > 0).mean(), "all_fell": 100.0 * (came < 0).mean(), "first_ten_itself": came[high].mean(), "last_ten_itself": came[low].mean(), "said_up": 100.0 * (said > 0).mean()})
        if n % 10 == 0:
            log.info("%s of %s evenings", n, len(market.evenings))
    return pd.DataFrame(out).set_index("when") if out else pd.DataFrame()


def luck(x: np.ndarray) -> float:
    """The chance that a model that knows nothing looks this good: sessions drawn in blocks, the largest over the block lengths."""
    seen, flat, out = float(tl.t_of(x[:, None])[0]), x - x.mean(), 0.0
    for block in BLOCKS:
        best = np.concatenate([tl.t_of(flat[tl.drawn(len(x), block, DRAWS // 40, SEED + k)].T) for k in range(40)])
        out = max(out, float((1 + (best >= seen).sum()) / (len(best) + 1)))
    return out


def look(table: Frame) -> dict[str, Any]:
    """The registered look."""
    if len(table) < LEAST_DAYS:
        return {"version": VERSION, "status": "NO VERDICT", "sessions": len(table)}
    mean, early = table.mean(), table.index <= pd.Timestamp(HALF)
    halves, chance = [float(table["model"][early].mean()), float(table["model"][~early].mean())], luck(table["model"].to_numpy())
    good = chance <= LEVEL and min(halves) > 0 and mean["model"] > max(mean["yesterday"], mean["week"])
    return {"version": VERSION, "status": "CANDIDATE" if good else "NOT SHOWN", "sessions": len(table), "rank_correlation": round(float(mean["model"]), 4), "chance_of_luck": round(chance, 6), "halves": [round(h, 4) for h in halves],
            "simple": {"yesterday": round(float(mean["yesterday"]), 4), "week": round(float(mean["week"]), 4)},
            "described": {k: round(float(mean[k]), 4) for k in table.columns if k not in ("model", "yesterday", "week")} | {"first_ten_after_cost": round(float(mean["first_ten_itself"]) - COST, 4), "last_ten_sold_after_cost": round(-float(mean["last_ten_itself"]) - COST, 4)}}


def read(target: Path) -> None:
    """The bars of today's NIFTY 500 to a file on this machine; needs the keys."""
    import fundamental_load as fl
    import nse_industry
    import ranked_lists as rl
    import share_codes
    from momentum_paper import upstox_loader
    url, token = os.environ.get("DATABASE_URL", ""), os.environ.get("UPSTOX_ANALYTICS_TOKEN", "").strip()
    if not (url and token):
        raise RuntimeError("DATABASE_URL and UPSTOX_ANALYTICS_TOKEN are required")
    members = share_codes.current(nse_industry.members(), share_codes.read(fl.Db(url), dt.datetime.now(rl.ed.IST).date()))
    one = upstox_loader(token, today=tm.LAST, days=1000)
    bars = rg.read_all({s: "NSE_EQ|" + row["isin"] for s, row in members.items()}, one, pause=0.3)
    if len(bars) < 400 or any(b.index[-1].date() > tm.LAST for b in bars.values()):
        raise RuntimeError(f"{len(bars)} stocks have bars, or a day after {tm.LAST} was sent")
    pd.concat(bars, names=["stock", "day"]).to_parquet(target)
    log.info("%s stocks have bars", len(bars))


def compare(market: Market, model: Any, tokens: Any, torch: Any, theirs: Any, pick: Callable[..., Any]) -> float:
    """The largest difference, in points of %, between our quick way and the authors' program on one evening, both giving the likeliest answer."""
    evening = market.evenings[0]
    mine = market.stocks(evening)[:20]
    x, known, coming = market.question(evening, mine)
    ours = asker(model, tokens, torch, pick, samples=1, one=True)(x, known, coming, 1)
    index = market.index
    frames = [pd.DataFrame(x[i], columns=[*(f.lower() for f in FIELDS), "amount"]) for i in range(len(mine))]
    answers = theirs(model, tokens, device="cpu", max_context=512).predict_batch(frames, [pd.Series(index[evening - CONTEXT + 1:evening + 1])] * len(mine), [pd.Series(index[evening + 1:evening + 2])] * len(mine), 1, T=WARMTH, top_k=1, top_p=SURE, sample_count=1, verbose=False)
    return float(100.0 * np.abs(ours - np.array([a["close"].iloc[0] / x[i, -1, 3] - 1.0 for i, a in enumerate(answers)])).max())


def main(argv: Sequence[str] | None = None) -> int:
    """CLI; see the top of the file."""
    parser = argparse.ArgumentParser(description=__doc__)
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--read", action="store_true", help="the bars to the file; the only step with keys")
    which.add_argument("--check", action="store_true", help="data, comparison with the authors' program, time; no result")
    which.add_argument("--study", action="store_true", help="the registered look: once")
    parser.add_argument("--bars", type=Path, required=True)
    parser.add_argument("--revisions", nargs=2, default=(None, None), metavar=("MODEL", "TOKENS"), help="the exact versions of the two downloads")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        if args.read:
            read(args.bars)
            return 0
        if any(os.environ.get(k) for k in ("DATABASE_URL", "UPSTOX_ANALYTICS_TOKEN")):
            raise RuntimeError("the borrowed program must not run beside a key")
        whole = pd.read_parquet(args.bars)
        market = Market({s: b.droplevel("stock") for s, b in whole.groupby(level="stock")})
        import torch
        from model import Kronos, KronosPredictor, KronosTokenizer          # the authors' repository, put on the path by the workflow
        from model.kronos import sample_from_logits
        model, tokens = Kronos.from_pretrained(MODEL, revision=args.revisions[0]).eval(), KronosTokenizer.from_pretrained(TOKENS, revision=args.revisions[1]).eval()
        if args.study:
            if not all(args.revisions):
                raise RuntimeError("the look needs the versions the check has named")
            print(json.dumps(look(days(market, asker(model, tokens, torch, sample_from_logits))), sort_keys=True))
            return 0
        counts = [len(market.stocks(e)) for e in market.evenings]
        differ = compare(market, model, tokens, torch, KronosPredictor, sample_from_logits)
        begun = time.time()
        asker(model, tokens, torch, sample_from_logits)(*market.question(market.evenings[0], market.stocks(market.evenings[0])), 1)
        minutes = (time.time() - begun) * len(market.evenings) / 60.0
        from huggingface_hub import HfApi
        versions = {name: HfApi().model_info(name).sha for name in (MODEL, TOKENS)}
        print(json.dumps({"version": VERSION, "versions": versions, "evenings": len(counts), "stocks_fewest": min(counts), "stocks_middle": float(np.median(counts)), "largest_difference_to_authors_pct": round(differ, 5), "minutes_for_the_look": round(minutes, 1), "ready": bool(len(counts) >= LEAST_DAYS and min(counts) >= LEAST_STOCKS and differ < 0.01 and minutes < 300)}, sort_keys=True))
    except Exception as exc:          # a driver's text could carry the address
        log.error("broke off: %s", exc if type(exc) is RuntimeError else type(exc).__name__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
