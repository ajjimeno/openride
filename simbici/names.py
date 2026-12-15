"""The project's name, the name it had before, and the compatibility helpers between them.

The project was called ``openride`` before it became ``simbici``. Everything a user or a peer may
still hold under the old name keeps working:

- environment variables: ``SIMBICI_X`` first, then ``OPENRIDE_X`` (``env("HOME")``);
- the data folder: ``~/.openride`` is moved to ``~/.simbici`` once (config.home);
- cookies, headers and other wire or stored identifiers: the new name is written, the old one is
  still accepted (``legacy``), and where an older peer compares a value for equality the old
  value is the one sent (see the callers).

Only this module (and the few places it lists in tests/test_rename.py's allowlist) spells the
old name: everything else derives it from ``LEGACY_NAME``.
"""
from __future__ import annotations

import os
from typing import Mapping, Optional

NAME = "simbici"
LEGACY_NAME = "openride"

ENV_PREFIX = NAME.upper() + "_"
LEGACY_ENV_PREFIX = LEGACY_NAME.upper() + "_"


def env(name: str, default: Optional[str] = None, environ: Optional[Mapping[str, str]] = None) -> Optional[str]:
    """The setting ``name`` (without prefix, e.g. ``"HOME"``) from the environment:
    ``SIMBICI_<name>`` when set, else the old ``OPENRIDE_<name>``, else ``default``."""
    environ = os.environ if environ is None else environ
    for key in (ENV_PREFIX + name, LEGACY_ENV_PREFIX + name):
        if key in environ:
            return environ[key]
    return default


def env_set(name: str, environ: Optional[Mapping[str, str]] = None) -> bool:
    """Whether ``SIMBICI_<name>`` or ``OPENRIDE_<name>`` is set at all."""
    return env(name, None, environ) is not None


def legacy(identifier: str) -> str:
    """The same identifier under the old name: ``simbici_session`` -> ``openride_session``,
    ``X-Simbici-Group`` -> ``X-Openride-Group``, ``SIMBICI_HOME`` -> ``OPENRIDE_HOME``."""
    return (identifier.replace(NAME, LEGACY_NAME)
            .replace(NAME.capitalize(), LEGACY_NAME.capitalize())
            .replace(NAME.upper(), LEGACY_NAME.upper()))


def both(identifier: str) -> tuple[str, str]:
    """``(identifier, legacy(identifier))``: the new name first."""
    return identifier, legacy(identifier)


def first(mapping, identifier: str, default=None):
    """``mapping[identifier]``, else ``mapping[legacy(identifier)]`` (cookies, headers, keys)."""
    for k in both(identifier):
        v = mapping.get(k)
        if v is not None:
            return v
    return default


def wire(identifier: str) -> str:
    """The spelling to *send* where a peer that may be older compares the name exactly (HTTP
    header names, protocol codes): the old one, which old and new peers both accept (they
    read with ``first``). Switch this to the new name once old peers are gone."""
    return legacy(identifier)
