"""The suite summary that separates a missing browser from a real failure."""

from __future__ import annotations

from .conftest import missing_browser


def test_only_a_missing_binary_counts_as_missing_browser() -> None:
    assert missing_browser(
        "Error: BrowserType.launch: Executable doesn't exist at /c/ms-playwright/x"
    )
    assert not missing_browser("AssertionError: mark is 5px off its data position")
    assert not missing_browser("FileNotFoundError: Executable doesn't exist: ffmpeg")
    assert not missing_browser("Error: BrowserType.launch: playwright sandbox denied")
