"""Shared by every test."""
import sys

import pandas as pd
import pytest


@pytest.fixture(autouse=True)
def main_module_put_back():
    """Streamlit's page harness leaves the page as `__main__`; a later test that starts a process would then load the page. Put the real one back after every test (not with `monkeypatch`: a test may undo that itself)."""
    real = sys.modules["__main__"]
    yield
    sys.modules["__main__"] = real


@pytest.fixture(autouse=True)
def no_minutes_from_outside(monkeypatch):
    """The pages complete the newest day from its minutes: in a test nobody answers, whatever day it is."""
    import page_stocks
    monkeypatch.setattr(page_stocks, "minutes", lambda key, day, token, url: pd.DataFrame())
    monkeypatch.setattr(page_stocks, "_quotes", lambda keys, token: {})
