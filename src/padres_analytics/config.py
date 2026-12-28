"""Project paths and configuration constants."""

from __future__ import annotations

import logging
import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"

# Allow env override so tests and alternate worktrees can point elsewhere.
if "PADRES_DB_PATH" in os.environ:
    _env = Path(os.environ["PADRES_DB_PATH"])
    if _env.suffix != ".db":
        raise ValueError(f"PADRES_DB_PATH must end in .db, got: {_env}")
    DUCKDB_PATH = _env
else:
    DUCKDB_PATH = DATA_DIR / "duckdb" / "padres.db"

# MLB API team constants — never hardcode inline; always import from here.
PADRES_TEAM_ID = 135  # MLB Stats API
# Seasons where a higher Savant swing_length percentile is a longer swing, checked against
# measured feet. 2023-2025 rank the other way (2025 correlation -0.94, 2026 +0.95). Add a
# new season only after the same check.
SWING_LENGTH_SEASONS = frozenset({2026})

BREF = "SDP"  # Baseball-Reference bwar_* tables
RETRO = "SDN"  # Retrosheet event/game files

MLB_STATS_API_BASE = "https://statsapi.mlb.com/api/v1"

INBOX_DIR = PROJECT_ROOT / "inbox"
CARDS_DIR = DATA_DIR / "cards"

# Where the public site keeps its data files. ``pad daily`` rewrites the cutting-room
# page data here; point XFRIARS_SITE_DATA elsewhere if the site repo lives elsewhere.
SITE_DATA_DIR = Path(
    os.environ.get("XFRIARS_SITE_DATA", str(PROJECT_ROOT.parent / "xfriars" / "src" / "data"))
)

# Long-form articles (Medium deep dives). Sources are authored under
# articles/<slug>/; rendered output lands in docs/articles/<slug>/ which is the
# GitHub Pages root, so each article gets a public URL for Medium's
# "Import a story" flow (sets the canonical link back to us).
ARTICLES_SRC_DIR = PROJECT_ROOT / "articles"
DOCS_DIR = PROJECT_ROOT / "docs"
ARTICLES_OUT_DIR = DOCS_DIR / "articles"

# Public base URL for rendered articles. Override with PADRES_PAGES_BASE_URL if a
# custom domain is configured. Trailing slash is normalized off.
PAGES_BASE_URL = os.environ.get(
    "PADRES_PAGES_BASE_URL", "https://robsavage619.github.io/xfriars-engine"
).rstrip("/")


def likeness_off() -> bool:
    """True when PADRES_NO_LIKENESS is set: no player headshot or team logo on any card.

    Read at call time so a takedown needs only the env var and a re-render.
    """
    return os.environ.get("PADRES_NO_LIKENESS", "").strip().lower() in {"1", "true", "yes", "on"}


def configure_logging(level: int = logging.INFO) -> None:
    """Configure root logger for CLI and library entrypoints.

    Args:
        level: Logging level constant. Defaults to INFO.
    """
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
