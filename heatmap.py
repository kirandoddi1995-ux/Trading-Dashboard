"""The heatmap: every F&O stock as a tile coloured by its move, by sector or from the biggest rise to the biggest fall. A description of what has happened, not a signal.

Failure model (written before the code):
- Names and sectors come from files and a provider: every word is escaped before it becomes a part of the page.
- Colour alone must not carry the message (a tenth of all men cannot tell red from green): each tile has its signed figure, and the price stands on it: what shows only under a mouse does not exist on a phone.
- One stock at +20% must not make all others look grey: the colour is full from FULL % on.
- "From today's open" needs an opening price: a stock without one is left out of that view, never shown as 0.
- The futures groups are of the last evening's file, the moves of now: the page says both days. On the day of an expiry there are no groups (`fo_positioning` says why).
"""
from __future__ import annotations

import html
from collections.abc import Mapping

import pandas as pd

FULL, QUIET, RISE, FALL, INK = 3.0, (34, 48, 44), (27, 125, 83), (178, 63, 56), "#F4F1E8"          # INK is readable on all three (at least 4.5 to 1)
GROUPS = ("long build-up", "short build-up", "short covering", "long unwinding")
MEANS = {"long build-up": "price up, more contracts open", "short build-up": "price down, more contracts open", "short covering": "price up, fewer contracts open", "long unwinding": "price down, fewer contracts open"}
MOST = 50
VIEWS = ("All", f"{MOST} most traded", "Rises", "Falls", *(g.capitalize() for g in GROUPS))
OTHER = "Other"


def colour(change: float) -> str:
    """The tile's colour: from the quiet one at 0 to full green or red at FULL %."""
    part, full = min(abs(change) / FULL, 1.0), RISE if change > 0 else FALL
    return "#" + "".join(f"{round(q + (f - q) * part):02X}" for q, f in zip(QUIET, full, strict=True))


def moves(rows: pd.DataFrame, industry: Mapping[str, str], groups: Mapping[str, str | None], normal: Mapping[str, float], *, from_open: bool = False) -> pd.DataFrame:
    """stock, price, move (in %), sector, group, usual (rupees traded on a normal day), from the rows of `intraday_view.table`; the biggest rise first."""
    move = ((1 + rows["change %"] / 100) / (1 + rows["gap %"] / 100) - 1) * 100 if from_open else rows["change %"]
    out = pd.DataFrame({"stock": rows["stock"], "price": rows["price"], "move": move, "sector": [industry.get(s, OTHER) for s in rows["stock"]], "group": [groups.get(s) or "" for s in rows["stock"]], "usual": [normal.get(s, 0.0) for s in rows["stock"]]})
    return out[out["move"].notna()].sort_values(["move", "stock"], ascending=[False, True], kind="stable").reset_index(drop=True)


def pick(found: pd.DataFrame, view: str, name: str = "") -> pd.DataFrame:
    """The tiles of one view whose name holds the typed letters, order unchanged."""
    if view == VIEWS[1]:
        found = found[found.index.isin(found["usual"].nlargest(MOST).index) & (found["usual"] > 0)]
    elif view in ("Rises", "Falls"):
        found = found[found["move"] > 0] if view == "Rises" else found[found["move"] < 0]
    elif view != VIEWS[0]:
        found = found[found["group"] == view.lower()]
    return found[found["stock"].str.contains(name.strip().upper(), regex=False)] if name.strip() else found


def _tiles(rows: pd.DataFrame) -> str:
    """The tiles of these rows."""
    return "<div class='hm'>" + "".join(f"<div style='background:{colour(r.move)}'><b>{html.escape(r.stock)}</b><span>{r.move:+.2f}%</span> <i>{r.price:,.{0 if r.price >= 1000 else 1}f}</i></div>" for r in rows.itertuples()) + "</div>"


def draw(rows: pd.DataFrame, by_sector: bool) -> str:
    """The whole map as one piece of page. With sectors: the one with the best middle stock first, each with how many rise and fall."""
    look = (f"<style>.hm{{display:grid;grid-template-columns:repeat(auto-fill,minmax(7rem,1fr));gap:4px;margin:0 0 1rem}}.hm>div{{border-radius:.35rem;padding:.4rem .55rem;color:{INK};min-width:0}}"
            ".hm b{display:block;font-size:.78rem;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.hm span{font-size:.82rem;font-variant-numeric:tabular-nums}.hm i{font-style:normal;font-size:.72rem;font-variant-numeric:tabular-nums;white-space:nowrap}.hmt{display:flex;gap:.7rem;align-items:baseline;margin:.2rem 0 .35rem}.hmt small{opacity:.75}</style>")
    if not by_sector:
        return look + _tiles(rows)
    parts = sorted(rows.groupby("sector"), key=lambda g: (g[0] == OTHER, -g[1]["move"].median(), g[0]))
    return look + "".join(f"<div class='hmt'><strong>{html.escape(str(name))}</strong><small>middle stock {part['move'].median():+.2f}%, {int((part['move'] > 0).sum())} up, {int((part['move'] < 0).sum())} down</small></div>{_tiles(part)}" for name, part in parts)
