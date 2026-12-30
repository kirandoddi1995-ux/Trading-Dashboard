"""The money of the day as a moving picture: in the middle the market, to the right the sectors and stocks that seem to be bought, to the left those that seem to be sold. The figures are those of `board.money`: a rough estimate, no forecast.

Failure model (written before the code):
- Names come from files: every word is escaped. A long sector name is cut, never written over its amount.
- It must not look as if money moved from the left stocks to the right ones: both sides stand apart around the market, and the page says that every share bought was sold by somebody.
- Colour alone must not carry the message: each side has its heading, each amount its sign, and the dots run towards the market on one side and away from it on the other.
- A day on which nothing is sold (or bought) on balance: that side says so.
- One giant must not hide the others: a ribbon is as wide as its amount, but never thinner than THIN.
- Movement disturbs some people: it stops when their device asks for that, or by the switch on the page.
"""
from __future__ import annotations

import pandas as pd

import board

WIDE, SECTORS, STOCKS, ROW, THICK, THIN = 1200, 6, 2, 50, 26.0, 1.5
STOCK, SECTOR, HUB = 175, 225, 130          # widths of the boxes
SECTOR_AT, LONG = 255, 23          # where the left sector box begins; letters of a sector name that fit
LOOK = """<style>text{font-family:'Instrument Sans','Segoe UI',Roboto,Helvetica,Arial,sans-serif;fill:INK;font-size:15px}.n{font-weight:600}.s{fill:SOFT;font-size:13px}.m{text-anchor:middle}.e{text-anchor:end}
.d{fill:none;stroke-linecap:round;stroke-dasharray:.1 15}MOVE@media (prefers-reduced-motion:reduce){.d{animation:none!important}}</style>"""
MOVE = ".d{animation:r 1.3s linear infinite}@keyframes r{to{stroke-dashoffset:-15.1}}"


def _amount(crore: float) -> str:
    """A signed amount; small ones with a decimal."""
    return f"{crore:+,.{0 if abs(crore) >= 10 else 1}f} cr"


def _ribbon(x1: float, y1: float, x2: float, y2: float, wide: float, colour: str) -> str:
    """A band between two boxes with dots that run from the first point to the second."""
    middle = (x1 + x2) / 2
    path = f"M{x1:.1f} {y1:.1f}C{middle:.1f} {y1:.1f} {middle:.1f} {y2:.1f} {x2:.1f} {y2:.1f}"
    return f"<path d='{path}' fill='none' stroke='{colour}' stroke-opacity='.28' stroke-width='{wide:.1f}'/><path class='d' d='{path}' stroke='{colour}' stroke-width='{min(max(wide * .3, 2.6), 5):.1f}'/>"


def _box(x: float, y: float, wide: float, colour: str, first: str, second: str, right: str) -> str:
    """A box with a name, a line under it, and an amount on its right."""
    return (f"<rect x='{x}' y='{y - 21:.1f}' width='{wide}' height='42' rx='9' fill='{board.CARD}' stroke='{colour}' stroke-opacity='.65'/><text class='n' x='{x + 11}' y='{y - 3:.1f}'>{board.words(first)}</text>"
            f"<text class='s' x='{x + 11}' y='{y + 14:.1f}'>{board.words(second)}</text><text class='e' x='{x + wide - 11}' y='{y + 14:.1f}' style='fill:{colour};font-weight:600'>{right}</text>")


def _change(x: float) -> str:
    """The change of a price."""
    return f"{'▲' if x > 0 else '▼' if x < 0 else '■'} {abs(x):.2f}%"


def sides(shares: pd.DataFrame) -> dict[str, list[dict]]:
    """{"in", "out"}: the SECTORS with the most money on balance that way, each with its middle change and the STOCKS that carry it most."""
    out: dict[str, list[dict]] = {"in": [], "out": []}
    for name, g in shares.groupby("sector"):
        net = float(g["net"].sum())
        if net:
            sign = 1 if net > 0 else -1
            leading = g[g["net"] * sign > 0].assign(size=lambda t: t["net"].abs()).sort_values(["size", "stock"], ascending=[False, True]).head(STOCKS)
            out["in" if net > 0 else "out"].append({"sector": str(name), "net": net, "change": float(g["change"].median()), "stocks": leading[["stock", "net", "change"]].to_dict("records")})
    return {side: sorted(found, key=lambda s: (-abs(s["net"]), s["sector"]))[:SECTORS] for side, found in out.items()}


def draw(shares: pd.DataFrame, moving: bool = True) -> str:
    """The whole picture as a drawing; `shares`: `board.shares`."""
    both = sides(shares)
    total = shares.groupby("sector")["net"].sum()
    amounts = {"in": float(total[total > 0].sum()), "out": float(total[total < 0].sum())}
    rows = max(2, *(sum(max(1, len(s["stocks"])) for s in found) for found in both.values()))
    high, top = rows * ROW + 90, 70
    centre = top + rows * ROW / 2
    scale = THICK / max([abs(x) for found in both.values() for s in found for x in (s["net"], *(k["net"] for k in s["stocks"]))] or [1.0])
    wide = lambda crore: max(abs(crore) * scale, THIN)          # noqa: E731
    hub_left, lines, boxes = (WIDE - HUB) / 2, "", ""
    tall = max(120.0, *(sum(wide(s["net"]) + 6 for s in found) + 24 for found in both.values()))
    for side, found in both.items():
        colour, y = (board.UP if side == "in" else board.DOWN), centre - sum(max(1, len(s["stocks"])) for s in found) * ROW / 2
        at_hub = centre - sum(wide(s["net"]) + 6 for s in found) / 2 + 3
        for s in found:
            height = max(1, len(s["stocks"])) * ROW
            middle, w = y + height / 2, wide(s["net"])
            name = s["sector"] if len(s["sector"]) <= LONG else s["sector"][:LONG - 1].rstrip() + "…"
            if side == "in":
                lines += _ribbon(hub_left + HUB, at_hub + w / 2, WIDE - SECTOR_AT - SECTOR, middle, w, colour)
            else:
                lines += _ribbon(SECTOR_AT + SECTOR, middle, hub_left, at_hub + w / 2, w, colour)
            boxes += _box(WIDE - SECTOR_AT - SECTOR if side == "in" else SECTOR_AT, middle, SECTOR, colour, name, f"middle {_change(s['change'])}", _amount(s["net"]))
            for k, stock in enumerate(s["stocks"]):
                at = y + (k + .5) * ROW
                lines += _ribbon(WIDE - SECTOR_AT, middle, WIDE - STOCK - 5, at, wide(stock["net"]), colour) if side == "in" else _ribbon(STOCK + 5, at, SECTOR_AT, middle, wide(stock["net"]), colour)
                boxes += _box(WIDE - STOCK - 5 if side == "in" else 5, at, STOCK, colour, stock["stock"], _change(stock["change"]), _amount(stock["net"]))
            y, at_hub = y + height, at_hub + w + 6
        x = WIDE - 5 if side == "in" else 5
        boxes += f"<text class='n{' e' if side == 'in' else ''}' x='{x}' y='28' style='font-size:19px;fill:{colour}'>{'More bought than sold' if side == 'in' else 'More sold than bought'}: {_amount(amounts[side])}</text>"
        boxes += "" if found else f"<text class='s m' x='{WIDE * (.8 if side == 'in' else .2):.0f}' y='{centre:.0f}'>No sector on this side now.</text>"
    net = amounts["in"] + amounts["out"]
    hub = (f"<rect x='{hub_left}' y='{centre - tall / 2:.1f}' width='{HUB}' height='{tall:.1f}' rx='22' fill='#1B2623' stroke='{board.MARK}' stroke-width='1.5'/><text class='n m' x='{WIDE / 2}' y='{centre - 22:.1f}'>The market</text><text class='s m' x='{WIDE / 2}' y='{centre - 3:.1f}'>{len(shares)} F&amp;O stocks</text>"
           f"<text class='n m' x='{WIDE / 2}' y='{centre + 24:.1f}' style='font-size:19px;fill:{board.UP if net > 0 else board.DOWN if net < 0 else board.INK}'>{_amount(net)}</text>")
    return f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 {WIDE} {high:.0f}' width='{WIDE}' height='{high:.0f}'>{LOOK.replace('MOVE', MOVE if moving else '').replace('INK', board.INK).replace('SOFT', board.SOFT)}{lines}{hub}{boxes}</svg>"


def words(shares: pd.DataFrame) -> str:
    """The same in words, for those who cannot see it."""
    return "; ".join(f"{'more bought' if side == 'in' else 'more sold'}: " + (", ".join(f"{s['sector']} {_amount(s['net'])}, middle stock {s['change']:+.2f}% ({', '.join(f"{x['stock']} {_amount(x['net'])}, {x['change']:+.2f}%" for x in s['stocks'])})" for s in found) or "no sector") for side, found in sides(shares).items())


def picture(shares: pd.DataFrame, moving: bool = True) -> str:
    """The drawing as a piece of page; on a phone it is pushed sideways instead of shrinking until nobody can read it."""
    return board.LOOK + f"<div class='bd' tabindex='0' role='region' aria-label='Where the money goes' style='overflow-x:auto;background:{board.CARD};border:1px solid {board.LINE};border-radius:.8rem;padding:.7rem;color-scheme:dark'>{board._image(draw(shares, moving), words(shares), 'width:100%;min-width:860px;display:block')}</div>"
