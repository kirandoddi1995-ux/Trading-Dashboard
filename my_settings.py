"""The owner's money and limits: stored once, used by every page that works out a size."""
from __future__ import annotations

import logging
import math
from collections.abc import Callable, Mapping, MutableMapping
from typing import Any

log = logging.getLogger("my_settings")
KEPT = "_choices_kept"          # in the session: what the database holds, or None when it could not be read
SESSION = "_choices_session"          # what stood in the controls last: it stays when it could not be stored
# the usual value, the lowest and the highest
CHOICES: dict[str, tuple[Any, float, float]] = {
    "sb_investment_capital": (1_000_000.0, 0.0, 1e12), "sb_max_risk_pct": (1.0, 0.5, 10.0), "sb_max_position_pct": (20.0, 1.0, 100.0), "sb_max_sector_pct": (30.0, 5.0, 100.0),
    "sb_max_day_loss_pct": (3.0, 0.5, 20.0), "sb_max_week_loss_pct": (6.0, 0.5, 40.0),          # the usual values are those of the program's own engine (quant_foundation.PortfolioRiskPolicy)
    "sb_max_month_loss_pct": (10.0, 0.5, 60.0), "sb_pause_after_two": (True, 0, 1),
    "sb_options_notrade_threshold": (15, 5, 50), "sb_require_mtf": (False, 0, 1)}


def usable(raw: Mapping[str, Any]) -> dict[str, Any]:
    """The stored choices that are still known and in range, each in its own type."""
    return {k: type(usual)(raw[k]) for k, (usual, low, high) in CHOICES.items() if isinstance(raw.get(k), (int, float)) and math.isfinite(raw[k]) and low <= raw[k] <= high}


def current(state: MutableMapping[str, Any], read: Callable[[], Mapping[str, Any]]) -> dict[str, Any]:
    """Each choice as it stands: this session's own, else the stored one (read once a session), else the usual one."""
    if KEPT not in state:
        try:
            state[KEPT] = usable(read())
        except Exception as exc:
            log.warning("Stored settings not read: %s", type(exc).__name__)
            state[KEPT] = None
    own = state.get("_preferences") or {}          # app_runtime.retain_preferences: a control's own key is gone on another page
    last = state.get(SESSION) or {}
    return {k: state[k] if k in state else own.get(k, last.get(k, (state[KEPT] or {}).get(k, usual))) for k, (usual, _, _) in CHOICES.items()}


def first(state: MutableMapping[str, Any], read: Callable[[], Mapping[str, Any]]) -> None:
    """Give the controls on the Settings page their values."""
    for k, value in current(state, read).items():
        if k not in state:
            state[k] = value


def keep(state: MutableMapping[str, Any], write: Callable[[dict[str, Any]], None]) -> bool:
    """Store the choices when one has changed; False when they hold for this session only. Unread stored ones are never written over."""
    now = state[SESSION] = {k: state[k] for k in CHOICES}
    if state[KEPT] is None:
        return False
    if now != {k: usual for k, (usual, _, _) in CHOICES.items()} | state[KEPT]:
        try:
            write(now)
        except Exception as exc:
            log.warning("Settings not stored: %s", type(exc).__name__)
            return False
        state[KEPT] = now
    return True
