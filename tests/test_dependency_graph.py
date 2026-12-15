from __future__ import annotations

import pytest

from padres_analytics.study.dependency_graph import Graph, GraphError


def graph() -> Graph:
    g = Graph()
    g.add("ev1", set())
    g.add("ev2", set())
    g.add("d1", {"ev1"})
    g.add("d2", {"d1", "ev2"})
    return g


def test_orphans_self_links_and_cycles_are_refused():
    g = graph()
    with pytest.raises(GraphError, match="orphan"):
        g.add("d3", {"nope"})
    with pytest.raises(GraphError, match="itself"):
        g.add("d3", {"d3"})
    with pytest.raises(GraphError, match="cycle"):
        g.link("d1", "d2")
    with pytest.raises(GraphError, match="already"):
        g.add("d1", set())
    with pytest.raises(GraphError, match="both ends"):
        g.link("d1", "zz")


def test_withdrawing_a_source_hides_every_descendant_and_only_them():
    g = graph()
    assert g.current() == {"ev1", "ev2", "d1", "d2"}
    g.invalidate("ev1")
    assert g.stale() == {"ev1", "d1", "d2"}
    assert g.current() == {"ev2"}
    with pytest.raises(GraphError):
        g.invalidate("zz")
