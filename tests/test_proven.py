"""proven: the answer stands first, and it agrees with the stored looks."""
import json
from pathlib import Path

from streamlit.testing.v1 import AppTest

import proven

ROOT = Path(__file__).resolve().parents[1]


def test_the_answer_comes_first_and_both_tables_follow():
    """The warning, then the tested ideas, then what is still being counted."""
    app = AppTest.from_string("import streamlit as st\nimport proven\nproven.show(st)").run()
    assert not app.exception and app.warning[0].value == proven.ANSWER and [len(d.value) for d in app.table] == [len(proven.TESTED), len(proven.COUNTING)]
    assert list(app.table[0].value.columns) == ["did it work?", "tested on"] and app.table[0].value.iloc[0, 0] == proven.TESTED[0][2]          # the verdict beside the idea


def test_it_says_no_direction_passed_only_while_that_is_so():
    """A stored look that ends as a candidate must be written into the table first."""
    looks = [json.loads((ROOT / name).read_text(encoding="utf-8"))["look"] for name in ("paper_models_look.json", "reason_guesses_look.json")]
    single = [json.loads((ROOT / name).read_text(encoding="utf-8"))["look"] for name in ("quiet_gap_look.json", "results_hold_look.json")]
    states = {r["status"] for look in looks for r in look.values()} | {r["status"] for r in single}
    assert states <= {"NOT SHOWN", "CONTROL", "TOO FEW DAYS"} and "No idea that says WHICH WAY has passed" in proven.ANSWER
