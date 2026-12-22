"""Loopback, token-guarded endpoints for the research worker. The service stays the only writer."""

from __future__ import annotations

import hmac
import json
import os
from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Any

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from padres_analytics import config
from padres_analytics.app import results
from padres_analytics.research import ledger
from padres_analytics.storage.db import SchemaVersionError, require_current_schema

router = APIRouter(prefix="/api/research")
LOOPBACK = {"127.0.0.1", "::1"}


def guard(request: Request) -> None:
    """Refuse non-loopback callers and anything without the shared token."""
    token = os.environ.get("PAD_RESEARCH_TOKEN")
    if not token:
        raise HTTPException(status_code=503, detail="research API disabled")
    host = request.client.host if request.client else ""
    given = request.headers.get("authorization", "")
    if host not in LOOPBACK or not hmac.compare_digest(given, f"Bearer {token}"):
        raise HTTPException(status_code=401, detail="refused")


def connection() -> Iterator[duckdb.DuckDBPyConnection]:
    """One short-lived write connection per request."""
    conn = duckdb.connect(str(config.DUCKDB_PATH))
    try:
        require_current_schema(conn, config.DUCKDB_PATH)
        yield conn
    except SchemaVersionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    finally:
        conn.close()


Conn = Annotated[duckdb.DuckDBPyConnection, Depends(connection)]


def lander(conn: Conn) -> ledger.Lander:
    """Send an accepted proposal through the same door as pasted output."""

    def land(payload: dict[str, Any]) -> dict[str, Any]:
        try:
            outcome = results.land(
                conn, json.dumps(payload), inbox=config.INBOX_DIR, cards_dir=config.CARDS_DIR
            )
        except results.ResultError as exc:
            return {"accepted": False, "error": str(exc)}
        return outcome.as_dict()

    return land


Land = Annotated[ledger.Lander, Depends(lander)]


def _now() -> datetime:
    return datetime.now(UTC)


def refusals(exc: ledger.RefusedError) -> JSONResponse:
    """Stable machine-readable refusal."""
    return JSONResponse(status_code=409, content={"code": exc.code, "detail": str(exc)})


class Enqueue(BaseModel):
    """A packet to freeze."""

    kind: str
    body: dict[str, Any]
    deadline: str
    template_version: str


class Lease(BaseModel):
    """Who is asking, and for how long."""

    owner: str
    seconds: int


class Dispatch(BaseModel):
    """Worst-case cost, as a decimal string."""

    owner: str
    max_usd: str


class Deliver(BaseModel):
    """The result exactly as sent, so its hash is the delivery key."""

    attempt: int
    raw: str


@router.post("/jobs", dependencies=[Depends(guard)])
def enqueue(body: Enqueue, conn: Conn) -> Any:
    """Freeze a packet as a job."""
    try:
        job_id, created = ledger.enqueue(
            conn, body.kind, body.body, body.deadline, body.template_version, _now()
        )
    except ledger.RefusedError as exc:
        return refusals(exc)
    return {"job_id": job_id, "created": created}


@router.post("/lease", dependencies=[Depends(guard)])
def lease(body: Lease, conn: Conn) -> Any:
    """Lease the next job, or return null."""
    try:
        return {"job": ledger.lease(conn, body.owner, body.seconds, _now())}
    except ledger.RefusedError as exc:
        return refusals(exc)


@router.post("/jobs/{job_id}/heartbeat", dependencies=[Depends(guard)])
def heartbeat(job_id: str, body: Lease, conn: Conn) -> Any:
    """Extend a lease."""
    try:
        ledger.heartbeat(conn, job_id, body.owner, body.seconds, _now())
    except ledger.RefusedError as exc:
        return refusals(exc)
    return {"ok": True}


@router.post("/jobs/{job_id}/dispatch", dependencies=[Depends(guard)])
def dispatch(job_id: str, body: Dispatch, conn: Conn) -> Any:
    """Reserve the cost. The only way spend begins."""
    try:
        reserved = ledger.dispatch(conn, job_id, body.owner, Decimal(body.max_usd), _now())
    except ledger.RefusedError as exc:
        return refusals(exc)
    return {"reserved_usd": str(reserved)}


@router.post("/jobs/{job_id}/deliver", dependencies=[Depends(guard)])
def deliver(
    job_id: str,
    body: Deliver,
    conn: Conn,
    land: Land,
) -> Any:
    """Apply one result exactly once."""
    try:
        return ledger.deliver(conn, job_id, body.attempt, body.raw, land, _now())
    except ledger.RefusedError as exc:
        return refusals(exc)


@router.get("/status", dependencies=[Depends(guard)])
def status(conn: Conn) -> Any:
    """Counts and money straight from the tables."""
    return ledger.status(conn)
