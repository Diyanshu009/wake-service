import pytest
import demo


def test_shortest():
    assert demo.shortest(1) == 2


def test_fast():
    assert demo.fast(2) == 4


@pytest.mark.parametrize("method", ["kou", "mehlhorn"])
def test_steiner(method):
    assert demo.core.steiner(3, method) in (3, -3)


def test_graph_len(graph):
    graph.add(1)
    assert len(graph) == 1


def test_dispatched():
    assert demo.dispatched(5) == 5


class TestSub:
    def setup_method(self):
        self.g = demo.core.Sub()

    def test_add(self):
        self.g.add(1)
