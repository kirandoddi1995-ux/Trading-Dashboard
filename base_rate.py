"""Description only (side branch): how often the ordinary stock of the 100 largest fell from open to close, and ended below the average one, January 2019 to January 2025. No signal is used."""
from pathlib import Path

import numpy as np
import pandas as pd

import exchange_probe as ep
import month_model as mm
import nse_fundamental_load as nse
import test_lab as lab

_, t, step, inside, _ = mm.ready(nse.make_get(ep.make_opener()), Path("old_days"))
used = inside.columns[inside.any()]
step, t, inside = step[used], {k: x[used] for k, x in t.items()}, inside[used]
member = lab.groups(t["value"], inside)
moves, month = lab.Moves(step, t, member["all"]), step.index.to_period("M")
use = np.asarray((month >= pd.Period(lab.JUDGED[0])) & (month <= pd.Period(lab.JUDGED[1])))
large = member["large"].to_numpy()
for held in (0, 1, 5, 20):
    made = moves.held(held)
    down, up = (lab.hit(large, made, large, side, use, moves.open) for side in (-1, 1))
    print("BASE", held, "fell", down, "rose", up, flush=True)
day = np.where(large, np.nan_to_num(moves.held(0)), 0)[use].sum(axis=1) / large[use].sum(axis=1)
print("BASE average stock open to close, % a day", round(float(day.mean() * 100), 4), flush=True)
