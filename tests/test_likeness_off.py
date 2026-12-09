"""PADRES_NO_LIKENESS removes every headshot and team logo; every card still passes its gate."""

from __future__ import annotations

from pathlib import Path

import pytest

from padres_analytics.render import cards, mlb_assets
from tests.test_nameplates import _dataset as _nameplates
from tests.test_pricefan import _TEAMS
from tests.test_pricefan import _dataset as _pricefan
from tests.test_render_dataset_snapshot import _HERO, _SCATTER, _SLIDER


@pytest.fixture()
def likeness_off(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Flag on, with a photo and a logo already cached and the network forbidden."""
    photos, logos = tmp_path / "photos", tmp_path / "logos"
    photos.mkdir()
    logos.mkdir()
    (photos / "592518.png").write_bytes(b"not a stand-in")
    (logos / "135.svg").write_text("<svg/>")
    monkeypatch.setattr(mlb_assets, "_PHOTOS_DIR", photos)
    monkeypatch.setattr(mlb_assets, "_LOGOS_DIR", logos)

    def no_network(url: str, dest: Path) -> None:
        raise AssertionError(f"likeness flag is set but {url} was fetched")

    monkeypatch.setattr(mlb_assets, "_fetch", no_network)
    monkeypatch.setenv("PADRES_NO_LIKENESS", "1")
    return tmp_path


def test_flag_off_by_default_serves_the_cache(
    likeness_off: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("PADRES_NO_LIKENESS")
    assert mlb_assets.player_photo_path(592518) is not None
    assert mlb_assets.team_logo_path("SDP") is not None


def test_flag_hides_cached_assets_and_urls(likeness_off: Path) -> None:
    assert mlb_assets.player_photo_path(592518) is None
    assert mlb_assets.team_logo_path("SDP") is None
    assert mlb_assets.mlb_photo_url(592518) is None
    assert mlb_assets.mlb_team_logo_url("SDP") is None
    assert cards._padres_logo() is None
    with_id = _HERO.model_copy(update={"facts": {"player_id": 592518}})
    assert cards._resolve_headshot(with_id) is None


def test_every_card_renders_through_its_gate_with_the_flag_on(likeness_off: Path) -> None:
    with_id = {"facts": {"padre_player_id": 592518}}
    cases = [
        (_SLIDER.model_copy(update=with_id), None),
        (_HERO.model_copy(update=with_id), None),
        (_SCATTER, None),
        (_nameplates(), None),
        (_pricefan([list(t) for t in _TEAMS]), None),
    ]
    for i, (dataset, card) in enumerate(cases):
        out = likeness_off / f"card{i}.png"
        cards._render_dataset(dataset, out, card)
        assert out.stat().st_size > 10_000
