"""One disposition per eligible row, and a frozen input manifest (plan section 4.1, item 01)."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Hashable, Iterable, Mapping, Sequence
from typing import Any

# The only two outcomes docs/evaluation.md reports for the original replay
# (12,381 scored, 1,076 without a positive denominator). Callers add more explicitly.
DISPOSITIONS = frozenset({"scored", "no_positive_denominator"})


class DispositionError(ValueError):
    """A row has no disposition, two dispositions, an unknown one, or is not eligible."""


def check_dispositions(
    eligible: Iterable[Hashable],
    assigned: Iterable[tuple[Hashable, str]],
    allowed: frozenset[str] = DISPOSITIONS,
) -> dict[str, int]:
    """Count rows by disposition, refusing anything but exactly one per eligible row.

    Raises:
        DispositionError: On a duplicate eligible key, a missing, repeated or unknown
            disposition, or a disposition for a row that is not eligible.
    """
    keys = list(eligible)
    if len(set(keys)) != len(keys):
        raise DispositionError("duplicate eligible key")
    seen: dict[Hashable, str] = {}
    for key, disp in assigned:
        if disp not in allowed:
            raise DispositionError(f"unknown disposition {disp!r} for {key!r}")
        if key in seen:
            raise DispositionError(f"two dispositions for {key!r}")
        seen[key] = disp
    if extra := set(seen) - set(keys):
        raise DispositionError(f"disposition for ineligible row {sorted(map(str, extra))[0]}")
    if missing := set(keys) - set(seen):
        raise DispositionError(f"no disposition for {sorted(map(str, missing))[0]}")
    return dict(Counter(seen.values()))


def manifest(inputs: Mapping[str, Sequence[Hashable]]) -> dict[str, Any]:
    """Row count and key digest per named input, plus one digest over all of them.

    Keys are sorted by their string form, so input order never changes the digest.
    """
    parts = {}
    for name in sorted(inputs):
        body = json.dumps(sorted(map(str, inputs[name])), separators=(",", ":"))
        parts[name] = {
            "rows": len(inputs[name]),
            "sha256": hashlib.sha256(body.encode()).hexdigest(),
        }
    whole = hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()
    return {"inputs": parts, "sha256": whole}


def frozen(recorded: Mapping[str, Any], inputs: Mapping[str, Sequence[Hashable]]) -> list[str]:
    """Names of inputs whose rows or digest differ from a recorded manifest (empty when frozen)."""
    now = manifest(inputs)
    names = set(recorded.get("inputs", {})) | set(now["inputs"])
    return sorted(n for n in names if recorded.get("inputs", {}).get(n) != now["inputs"].get(n))
