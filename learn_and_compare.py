"""PREREG23: learn the frozen trees and compare the live way with the whole history. No result: no mean, no hit rate."""
import base64
import gzip
import json
import logging
from pathlib import Path

import exchange_probe as ep
import month_model as mm
import nse_fundamental_load as nse
import option_range as om
import weak_live as wl

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
companies, t, step, inside, _ = mm.ready(nse.make_get(ep.make_opener()), Path("old_days"))
iv = om.table(Path("old_options"), companies)[0].reindex(index=step.index, columns=step.columns)
print("ready", step.shape, step.index[-1].date())
kept = wl.learn(step, t, inside, iv)
text = json.dumps(kept, separators=(",", ":"))
packed = base64.b64encode(gzip.compress(text.encode(), mtime=0)).decode()
for start in range(0, len(packed), 8000):
    print("TREES " + packed[start:start + 8000])
print("learnt", {k: v for k, v in kept.items() if k not in ("trees", "inputs")}, len(kept["trees"]), len(text))
wl.TREES = Path("weak_trees.json")
wl.TREES.write_text(text, encoding="utf-8")
print("same", wl.same(step, t, inside, iv))
print("spread", wl.spread(step, t, inside, iv))
