"""Evidence dependencies between decisions: validated links, no cycles, stale propagation.

A decision names the evidence and earlier decisions it rests on. Expiry or
invalidation of any required input marks every descendant stale. The original
text is kept: stale only removes a node from the current set.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import duckdb


class GraphError(ValueError):
    """A link was orphaned or would close a cycle."""


@dataclass
class Graph:
    """Nodes are decision or evidence IDs; an edge points from a node to what it needs."""

    needs: dict[str, set[str]] = field(default_factory=dict)
    invalid: set[str] = field(default_factory=set)

    def add(self, node: str, needs: set[str]) -> None:
        """Register a node and its inputs. Inputs must already exist (no orphans)."""
        if node in self.needs:
            raise GraphError(f"{node} already registered")
        if node in needs:
            raise GraphError("a node cannot need itself")
        missing = {n for n in needs if n not in self.needs}
        if missing:
            raise GraphError(f"orphan reference: {sorted(missing)[0]}")
        self.needs[node] = set(needs)

    def link(self, node: str, new: str) -> None:
        """Add an input to an existing node, refusing cycles and orphans."""
        if node not in self.needs or new not in self.needs:
            raise GraphError("both ends must exist")
        if node == new or self._reaches(new, node):
            raise GraphError(f"{node} -> {new} closes a cycle")
        self.needs[node].add(new)

    def _reaches(self, start: str, goal: str) -> bool:
        stack, seen = [start], set()
        while stack:
            cur = stack.pop()
            if cur == goal:
                return True
            if cur not in seen:
                seen.add(cur)
                stack.extend(self.needs.get(cur, ()))
        return False

    def invalidate(self, node: str) -> None:
        """Mark an input expired or invalid."""
        if node not in self.needs:
            raise GraphError(f"unknown node {node}")
        self.invalid.add(node)

    def stale(self) -> set[str]:
        """Every node that needs, directly or not, an invalid input, invalid ones included."""
        return {
            n
            for n in self.needs
            if n in self.invalid
            or any(self._reaches(i, bad) for i in self.needs[n] for bad in self.invalid)
        }

    def current(self) -> set[str]:
        """Nodes still eligible for a brief."""
        return set(self.needs) - self.stale()


def load(conn: duckdb.DuckDBPyConnection) -> Graph:
    """Rebuild the graph from stored `dependency` events."""
    g = Graph()
    for (payload,) in conn.execute(
        "SELECT payload FROM lab_events WHERE kind = 'dependency' ORDER BY recorded_at, item"
    ).fetchall():
        e = json.loads(payload)
        g.needs.setdefault(e["node"], set()).add(e["needs"])
        g.needs.setdefault(e["needs"], set())
    return g
