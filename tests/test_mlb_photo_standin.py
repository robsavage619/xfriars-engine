from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from padres_analytics.render import mlb_assets


def test_stand_in_image_counts_as_no_photo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """MLB answers a missing photo with a stand-in, so a card must get no photo at all."""
    stand_in = b"home plate graphic"
    real = b"a real headshot"
    monkeypatch.setattr(mlb_assets, "_PHOTOS_DIR", tmp_path)
    monkeypatch.setattr(mlb_assets, "_STAND_IN_MD5", {hashlib.md5(stand_in).hexdigest()})

    served = {1: stand_in, 2: real}
    monkeypatch.setattr(
        mlb_assets,
        "_fetch",
        lambda url, dest: dest.write_bytes(served[int(url.split("/people/")[1].split("/")[0])]),
    )

    assert mlb_assets.player_photo_path(1) is None
    assert not (tmp_path / "1.png").exists()
    assert mlb_assets.player_photo_path(2) == tmp_path / "2.png"

    (tmp_path / "3.png").write_bytes(stand_in)  # cached before the check existed
    assert mlb_assets.player_photo_path(3) is None
