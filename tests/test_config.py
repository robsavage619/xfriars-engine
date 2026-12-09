"""The article base URL is one setting, overridable by environment."""

from __future__ import annotations

import importlib

import pytest

from padres_analytics import config


def test_pages_base_url_default_is_one_normalized_value() -> None:
    assert config.PAGES_BASE_URL.startswith("https://")
    assert not config.PAGES_BASE_URL.endswith("/")


def test_pages_base_url_env_override_strips_trailing_slash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PADRES_PAGES_BASE_URL", "https://example.test/site/")
    try:
        assert importlib.reload(config).PAGES_BASE_URL == "https://example.test/site"
    finally:
        monkeypatch.delenv("PADRES_PAGES_BASE_URL")
        importlib.reload(config)
