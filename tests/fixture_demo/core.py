def helper(x):
    return x


def local_only(x):
    return x * 2


def kou(x):
    return x


def mehlhorn(x):
    return -x


ALGORITHMS = {"kou": kou, "mehlhorn": mehlhorn}


def steiner(x, method="kou"):
    return ALGORITHMS[method](x)


class Resetter:
    def __set__(self, obj, value):
        obj.__dict__["_cache"] = None
        obj.__dict__["_node"] = value


class Graph:
    _node = Resetter()

    def __init__(self):
        self._node = {}

    def __len__(self):
        return len(self._node)

    def add(self, n):
        self._node[n] = 1
        self._touch()

    def _touch(self):
        pass


class Sub(Graph):
    def add(self, n):
        super().add(n)
