"""Shared pytest setup. Tests are fully offline: no API key, no Azure, no network."""

import sys
from pathlib import Path

import pytest

# Let tests import the app modules (llm, storage, utils...) from the project root.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch, tmp_path):
    """Every test gets local storage in a temp folder and fake LLM settings."""
    import storage

    monkeypatch.delenv("AZURE_STORAGE_CONNECTION_STRING", raising=False)
    monkeypatch.setattr(storage, "LOCAL_ROOT", tmp_path / "data")
    monkeypatch.setenv("LLM_API_KEY", "test-key-not-real")
    monkeypatch.setenv("LLM_MODEL", "test-model")


@pytest.fixture(autouse=True)
def no_real_analyzers(monkeypatch):
    """Never start ruff/bandit in tests: by default they report nothing.

    Tests that want findings monkeypatch analyzers._run themselves.
    """
    import analyzers

    empty = {"ruff": "[]", "bandit": '{"results": []}'}
    monkeypatch.setattr(analyzers, "_run", lambda module, args, path: empty[module])
