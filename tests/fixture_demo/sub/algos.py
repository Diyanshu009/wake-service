__all__ = ["shortest", "fast"]
from demo.core import helper as _h


def shortest(x):
    return _h(x) + 1


def fast(x):
    from demo.core import local_only
    return local_only(x)


def hidden():  # not exported by __all__
    return 0
