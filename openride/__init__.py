"""Deprecated: this project is now ``simbici``. ``import openride`` and ``python -m openride``
keep working for a while; ``openride.x`` is the very same module as ``simbici.x`` (not a copy),
so scripts and qualified names from before the rename still resolve."""
import importlib
import importlib.abc
import importlib.util
import sys
import warnings

import simbici
from simbici import *  # noqa: F401,F403
from simbici import __version__  # noqa: F401

_OLD, _NEW = __name__, simbici.__name__
warnings.warn(f"the '{_OLD}' package is now '{_NEW}': import {_NEW} instead", DeprecationWarning, stacklevel=2)


class _Alias(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """``openride.a.b`` -> the already (or newly) imported ``simbici.a.b``."""

    def find_spec(self, fullname, path=None, target=None):
        if fullname.startswith(_OLD + ".") and fullname != _OLD + ".__main__":   # __main__ is the shim's own
            return importlib.util.spec_from_loader(fullname, self)
        return None

    def create_module(self, spec):
        return importlib.import_module(_NEW + spec.name[len(_OLD):])

    def exec_module(self, module):
        pass


if not any(isinstance(f, _Alias) for f in sys.meta_path):
    sys.meta_path.insert(0, _Alias())
