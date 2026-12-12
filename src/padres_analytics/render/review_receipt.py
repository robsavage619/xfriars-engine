"""Design-review receipts: a card PNG does not ship without a SHIP verdict on its exact bytes.

The dataviz-designer agent reviews a rendered card; a human or the agent then records the
verdict here with ``pad design-review``. Approve, export and post call ``require_ship``.
The gate checks that a receipt exists for this file's hash and says SHIP. It never judges
design, and re-rendering changes the hash, so a changed card needs a new review.
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

Verdict = Literal["SHIP", "REVISE"]

_DEFAULT_DIR = Path(__file__).resolve().parents[3] / "private" / "design_review" / "receipts"


class ReviewError(Exception):
    """A card has no SHIP receipt for its current bytes."""


def receipt_dir() -> Path:
    """Where receipts live; ``PAD_REVIEW_DIR`` overrides for tests and other checkouts."""
    override = os.environ.get("PAD_REVIEW_DIR")
    return Path(override) if override else _DEFAULT_DIR


def png_hash(png: Path) -> str:
    """SHA-256 of the file's bytes."""
    return hashlib.sha256(png.read_bytes()).hexdigest()


def record(png: Path, verdict: Verdict, *, taste_read: bool, note: str = "") -> Path:
    """Write a receipt for ``png``.

    Args:
        png: The rendered card.
        verdict: SHIP or REVISE, as the reviewer returned it.
        taste_read: True only if the review read TASTE.md and the visual taste ledger.
        note: Free text, such as the reviewer's one-line reason.

    Returns:
        The receipt path.
    """
    digest = png_hash(png)
    out = receipt_dir()
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{digest}.json"
    path.write_text(
        json.dumps(
            {
                "sha256": digest,
                "file": png.name,
                "verdict": verdict,
                "taste_read": taste_read,
                "note": note,
                "at": datetime.now(UTC).isoformat(timespec="seconds"),
            },
            indent=2,
        )
        + "\n"
    )
    return path


def require_ship(png: str | Path | None) -> None:
    """Raise ``ReviewError`` unless ``png`` has a SHIP receipt that read the taste files.

    Args:
        png: Card path; ``None`` (a draft with no card) passes, since nothing is drawn.

    Raises:
        ReviewError: Missing file, no receipt for its hash, a non-SHIP verdict, or a review
            that did not read the taste files.
    """
    if png is None:
        return
    path = Path(png)
    if not path.is_file():
        raise ReviewError(f"card not found: {path}")
    receipt = receipt_dir() / f"{png_hash(path)}.json"
    if not receipt.is_file():
        raise ReviewError(
            f"{path.name} has no design review. Run the dataviz-designer on this exact PNG, "
            f"then `pad design-review {path} --verdict SHIP --taste-read`."
        )
    data = json.loads(receipt.read_text())
    if data.get("verdict") != "SHIP":
        raise ReviewError(f"{path.name} was reviewed and the verdict was {data.get('verdict')}.")
    if not data.get("taste_read"):
        raise ReviewError(f"{path.name}: the review did not read TASTE.md and the taste ledger.")
