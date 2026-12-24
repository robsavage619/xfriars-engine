"""The Research Lab record: where each filed question stands, in the ledger's own states.

States and dates come from ``lab_questions``, which is append-only. The words come from
``private/lab_copy.toml``; every number in them must appear in the ledger row they describe.
"""

from __future__ import annotations

import tomllib
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field

from padres_analytics.export import ExportError, _Strict
from padres_analytics.tweets.verify import digit_audit

if TYPE_CHECKING:
    import duckdb

FILENAME = "lab.json"
COPY = Path(__file__).resolve().parents[3] / "private" / "lab_copy.toml"
STAGE = {"proposed": 0, "exploratory": 1, "registered": 2, "inconclusive": 3, "disputed": 3}
Standing = Literal["open", "under_way", "waiting", "missing_evidence", "unresolved", "supported",
                   "dropped"]  # fmt: skip


class Move(_Strict):
    """One dated change of state, as the ledger recorded it."""

    state: str
    on: date


class Range(_Strict):
    """A measured gain, its 95% range, and the gain that would have counted."""

    points: float
    lo: float
    hi: float
    bar: float


class Look(_Strict):
    """One version of the test, and how far it got."""

    question_id: str
    title: str
    note: str
    standing: Standing
    reached: int = Field(ge=0, le=4)
    moves: list[Move] = Field(min_length=1)
    range: Range | None = None


class Thread(_Strict):
    """One question a fan would ask, with every test filed under it."""

    id: str
    cleared: bool
    question: str
    argue: str
    wrote_first: str
    missing: str
    looks: list[Look] = Field(min_length=1)


class Lab(_Strict):
    """The page's data."""

    kind: Literal["lab"] = "lab"
    through: date
    threads: list[Thread]
    not_shown: int = Field(ge=0)


def standing(states: list[str]) -> tuple[Standing, int]:
    """Where a question stands and the furthest stage it reached, from its states in order."""
    now = states[-1]
    reached = max((4 if s == "supported" else STAGE.get(s, 0)) for s in states)
    if now == "blocked":
        return ("waiting" if "registered" in states else "missing_evidence"), reached
    named: dict[str, Standing] = {
        "proposed": "open", "exploratory": "open", "registered": "under_way",
        "inconclusive": "unresolved", "disputed": "unresolved", "supported": "supported",
        "retired": "dropped",
    }  # fmt: skip
    if now not in named:
        raise ExportError(f"the ledger holds a state the page cannot explain: {now}")
    return named[now], reached


def build_lab(conn: duckdb.DuckDBPyConnection, copy: Path = COPY) -> Lab:
    """Join the ledger's states to the plain words.

    Raises:
        ExportError: When a described question is not on file, or its words hold a number the
            ledger does not, or there is no copy file.
    """
    if not copy.exists():
        raise ExportError(f"the page's words are private and not on this machine: {copy}")
    cur = conn.execute("SELECT * FROM lab_questions ORDER BY question_id, revision")
    cols = [d[0] for d in cur.description]
    ledger: dict[str, list[dict[str, Any]]] = {}
    for row in cur.fetchall():
        rec = dict(zip(cols, row, strict=True))
        ledger.setdefault(rec["question_id"], []).append(rec)
    told: set[str] = set()
    threads = []
    for t in tomllib.loads(copy.read_text(encoding="utf-8"))["threads"]:
        looks, facts = [], {}
        for k in t.pop("looks"):
            qid = k["question_id"]
            if qid not in ledger:
                raise ExportError(f"question {qid} is not in the ledger")
            revs = ledger[qid]
            row = {f"{qid}.{c}": str(v) for c, v in revs[-1].items() if v is not None}
            facts |= row
            told.add(qid)
            if bad := digit_audit(f"{k['title']} {k['note']} {k.get('range', '')}", row):
                raise ExportError(f"{qid}: not in the ledger: {bad}")
            moves: list[Move] = []
            for r in revs:
                if not moves or moves[-1].state != r["state"]:
                    moves.append(Move(state=r["state"], on=r["recorded_at"].date()))
            now, reached = standing([m.state for m in moves])
            looks.append(Look(**k, standing=now, reached=reached, moves=moves))
        words = " ".join(t[f] for f in ("question", "argue", "wrote_first", "missing"))
        if bad := digit_audit(words, facts):
            raise ExportError(f"{t['id']}: not in the ledger: {bad}")
        threads.append(Thread(**t, looks=looks))
    if not threads:
        raise ExportError("no question has been described yet")
    return Lab(
        through=max(r["recorded_at"].date() for revs in ledger.values() for r in revs),
        threads=threads,
        not_shown=len(ledger) - len(told),
    )


def export_lab(conn: duckdb.DuckDBPyConnection, out_dir: Path) -> Path:
    """Write ``<out_dir>/lab.json``."""
    record = build_lab(conn)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / FILENAME
    path.write_text(record.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return path
