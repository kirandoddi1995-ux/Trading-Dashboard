"""Shared by every test."""
import sys

import pytest


@pytest.fixture(autouse=True)
def main_module_put_back():
    """Streamlit's page harness leaves the page as `__main__`; a later test that starts a process would then load the page. Put the real one back after every test (not with `monkeypatch`: a test may undo that itself)."""
    real = sys.modules["__main__"]
    yield
    sys.modules["__main__"] = real
