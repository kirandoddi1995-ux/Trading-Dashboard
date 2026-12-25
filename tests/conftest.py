"""Shared by every test."""
import sys

import pytest


@pytest.fixture(autouse=True)
def main_module_put_back(monkeypatch):
    """Streamlit's page harness leaves the page as `__main__`; a later test that starts a process would then load the page. Put the real one back after every test."""
    monkeypatch.setitem(sys.modules, "__main__", sys.modules["__main__"])
