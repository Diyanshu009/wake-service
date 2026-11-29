class Dispatcher:
    def __init__(self, func):
        self.func = func

    def _plain(self, *a):
        return self.func(*a)

    def _backend(self, *a):
        return self.func(*a)

    __call__ = _backend if False else _plain


@Dispatcher
def dispatched(x):
    return x


if True:
    def twice(x):
        return x
else:
    class twice:  # same name defined twice: both must be kept
        def __init__(self, x):
            pass
