"""The research worker: no database, no model client. Talks only to the loopback service."""

from __future__ import annotations

import json
import logging
import os
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol

import httpx

logger = logging.getLogger(__name__)


class Dispatcher(Protocol):
    """Runs one packet and returns the raw result text, whatever it contains."""

    max_usd: Decimal

    def run(self, packet: dict[str, Any], max_usd: Decimal) -> str:
        """Return the result exactly as produced."""
        ...


class FakeDispatcher:
    """Scripted stand-in. Each step is {"result": {...}}, {"raw": "..."} or {"raise": "..."}."""

    def __init__(self, script: list[dict[str, Any]], max_usd: Decimal = Decimal("0.10")) -> None:
        """Hold the script and the declared worst-case cost."""
        self.script = list(script)
        self.max_usd = max_usd
        self.calls: list[dict[str, Any]] = []

    def run(self, packet: dict[str, Any], max_usd: Decimal) -> str:
        """Play the next scripted step."""
        self.calls.append(packet)
        step = self.script.pop(0)
        if "raise" in step:
            raise RuntimeError(step["raise"])
        if "raw" in step:
            return step["raw"]
        return json.dumps(step["result"], sort_keys=True)


class Worker:
    """Lease, dispatch, run, outbox, deliver. Never retries a paid call."""

    def __init__(
        self,
        client: Any,
        owner: str,
        dispatcher: Dispatcher,
        outbox: Path,
        lease_seconds: int = 300,
    ) -> None:
        """Bind the service client, identity, dispatcher and outbox directory."""
        self.client = client
        self.owner = owner
        self.dispatcher = dispatcher
        self.outbox = outbox
        self.lease_seconds = lease_seconds
        outbox.mkdir(parents=True, exist_ok=True)
        (outbox / "refused").mkdir(exist_ok=True)

    def _flush(self) -> str | None:
        for path in sorted(self.outbox.glob("*.json")):
            item = json.loads(path.read_text(encoding="utf-8"))
            try:
                resp = self.client.post(
                    f"/api/research/jobs/{item['job_id']}/deliver",
                    json={"attempt": item["attempt"], "raw": item["raw"]},
                )
            except httpx.TransportError:
                return "pending"
            if resp.status_code == 200:
                path.unlink()
            elif resp.status_code == 409:
                path.replace(self.outbox / "refused" / path.name)
            else:
                return "pending"
        return None

    def run_once(self) -> str:
        """Do at most one job. Returns idle, delivered, pending, budget, halted or error."""
        if self._flush():
            return "pending"
        try:
            leased = self.client.post(
                "/api/research/lease", json={"owner": self.owner, "seconds": self.lease_seconds}
            )
        except httpx.TransportError:
            return "pending"
        job = leased.json().get("job") if leased.status_code == 200 else None
        if job is None:
            return "idle"
        base = f"/api/research/jobs/{job['job_id']}"
        try:
            gate = self.client.post(
                f"{base}/dispatch",
                json={"owner": self.owner, "max_usd": str(self.dispatcher.max_usd)},
            )
        except httpx.TransportError:
            return "pending"
        if gate.status_code != 200:
            code = gate.json().get("code", "")
            return "halted" if code == "HALTED" else "budget" if "BUDGET" in code else "error"
        try:
            raw = self.dispatcher.run(job["packet"], self.dispatcher.max_usd)
        except Exception:
            logger.exception("dispatcher failed on %s; the lease will expire", job["job_id"])
            return "error"
        name = f"{job['job_id']}.{job['attempt']}.json"
        tmp = self.outbox / f".{name}.tmp"
        tmp.write_text(
            json.dumps({"job_id": job["job_id"], "attempt": job["attempt"], "raw": raw}),
            encoding="utf-8",
        )
        os.replace(tmp, self.outbox / name)
        return self._flush() or "delivered"
