"""Keep the test suite offline and independent of the developer's .env.

Tests never call a real LLM and never read real keys, even when .env is filled in.
"""
import os

import dotenv

SECRET_KEYS = ("GEMMA_API_KEY", "GEMMA_MODEL", "GEMMA_BASE_URL", "LLM_PROVIDER", "ANTHROPIC_API_KEY",
               "ANTHROPIC_AUTH_TOKEN", "WISMO_MODEL")
for k in SECRET_KEYS:
    os.environ.pop(k, None)
dotenv.load_dotenv = lambda *a, **k: False      # the app calls this at runtime; make it a no-op in tests
os.environ["WISMO_OFFLINE"] = "1"


import pytest


@pytest.fixture(autouse=True)
def isolated_outbox(tmp_path, monkeypatch):
    monkeypatch.setenv("WISMO_DB", str(tmp_path / "demo.sqlite3"))
    monkeypatch.setenv("WISMO_SCAN_SECONDS", "0")
