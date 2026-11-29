import pytest
from demo.core import Graph


@pytest.fixture
def graph():
    return Graph()
