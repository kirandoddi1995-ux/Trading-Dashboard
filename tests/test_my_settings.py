"""The owner's money and limits: read once, stored when changed, never written over unread; and the table's rules."""
from pathlib import Path

import my_settings as ms

USUAL = {k: v[0] for k, v in ms.CHOICES.items()}


def test_a_stored_choice_comes_before_the_usual_one_and_the_session_before_both():
    """Out of range, of another type or no longer known: not taken. The database is asked once."""
    asked = []

    def read():
        """What the database holds."""
        asked.append(1)
        return {"sb_investment_capital": 200_000, "sb_max_risk_pct": 99.0, "sb_max_position_pct": "20", "sb_max_sector_pct": float("nan"), "sb_require_mtf": True, "gone": 1}
    state = {"sb_options_notrade_threshold": 25}
    ms.first(state, read)
    ms.first(state, read)
    assert asked == [1] and {k: state[k] for k in ms.CHOICES} == USUAL | {"sb_investment_capital": 200_000.0, "sb_require_mtf": True, "sb_options_notrade_threshold": 25}
    assert type(state["sb_investment_capital"]) is float
    other_page = {ms.KEPT: state[ms.KEPT], "_preferences": {"sb_max_risk_pct": 3.0}}
    assert ms.current(other_page, read)["sb_max_risk_pct"] == 3.0 and set(other_page) == {ms.KEPT, "_preferences"}


def test_only_a_change_is_stored_and_never_over_unread_ones():
    """Opening the page stores nothing; a change is stored once; when it fails it is said, and tried again."""
    written = []
    state = {}
    ms.first(state, dict)
    assert ms.keep(state, written.append) and written == []
    state["sb_max_risk_pct"] = 2.0
    assert not ms.keep(state, lambda now: 1 / 0) and ms.keep(state, written.append) and ms.keep(state, written.append)
    assert written == [USUAL | {"sb_max_risk_pct": 2.0}]
    state["sb_max_risk_pct"] = 1.0
    assert ms.keep(state, written.append) and written[-1] == USUAL
    away = {}
    ms.first(away, lambda: 1 / 0)
    away["sb_max_risk_pct"] = 5.0
    assert not ms.keep(away, written.append) and len(written) == 2
    for lost in ("sb_max_risk_pct", "sb_max_day_loss_pct"):          # on another page the controls are gone: what was chosen this session stays
        away[lost] = 1.5
    ms.keep(away, written.append)
    elsewhere = {k: v for k, v in away.items() if k not in ms.CHOICES}
    assert ms.current(elsewhere, dict)["sb_max_day_loss_pct"] == 1.5 == ms.current(elsewhere, dict)["sb_max_risk_pct"]
    away["sb_max_risk_pct"] = 5.0
    assert ms.current(away, dict)["sb_max_risk_pct"] == 5.0


def test_the_table_lets_an_owner_touch_only_its_own_row():
    """Row security is on and forced, each policy names the owner, no delete right."""
    sql = (Path(__file__).resolve().parents[1] / "sql" / "choices.sql").read_text(encoding="utf-8")
    assert "ENABLE ROW LEVEL SECURITY" in sql and "FORCE ROW LEVEL SECURITY" in sql and "GRANT SELECT,INSERT,UPDATE ON" in sql
    assert sql.count("CREATE POLICY") == 3 and sql.count("owner_id = current_setting('app.position_owner',true)") == 4
