"""Translations for what the servers show people: server-rendered pages (accounts service, race
server) and emails. The browser UI translates itself (simbici/web/i18n.js).

Strings live in ``simbici/locales/<lang>.json`` (``en.json`` is the source of truth), nested
objects addressed with dotted keys, ``{named}`` placeholders, and plurals as objects with
"one"/"other" picked by ``count``: the same format as the browser's locale files, checked by
``scripts/i18n_check.py``.

API errors that the browser shows go out as ``{"error": <English>, "code": <code>, "params": {}}``
(:func:`api_error`): the browser translates ``errors.<code>`` from its own locale files and falls
back to the English message.

Logs, CLI output and data (route and workout names) are not translated.
"""
from __future__ import annotations

import json
import re
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

from . import names

LOCALES_DIR = Path(__file__).resolve().parent / "locales"
LANGUAGES = {"en": "English", "es": "Español"}
DEFAULT = "en"
COOKIE = "simbici_lang"
_PLURAL_FORMS = {"zero", "one", "two", "few", "many", "other"}
_current: ContextVar[str] = ContextVar("simbici_lang", default=DEFAULT)


def _dict(lang: str) -> dict:
    return _load(str(LOCALES_DIR), lang)


@lru_cache(maxsize=None)
def _load(root: str, lang: str) -> dict:
    p = Path(root) / f"{lang}.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _lookup(d: Any, key: str) -> Any:
    for part in key.split("."):
        if not isinstance(d, dict):
            return None
        d = d.get(part)
    return d


def _plural(lang: str, n: float) -> str:
    # English and Spanish: 1 is "one", everything else "other". Add rules with new languages.
    return "one" if n == 1 else "other"


def _resolve(lang: str, key: str, params: dict) -> Optional[str]:
    v = _lookup(_dict(lang), key)
    if isinstance(v, dict) and "other" in v and set(v) <= _PLURAL_FORMS:
        v = v.get(_plural(lang, float(params.get("count", 0) or 0)), v["other"])
    return v if isinstance(v, str) else None


def tr(key: str, lang: Optional[str] = None, **params: Any) -> str:
    """The text for ``key`` in ``lang`` (default: the request's language, see
    :func:`language_middleware`; English when missing there; the key itself when missing
    everywhere), with ``{placeholders}`` filled from ``params``."""
    lang = lang or _current.get()
    s = _resolve(lang, key, params)
    if s is None and lang != DEFAULT:
        s = _resolve(DEFAULT, key, params)
    if s is None:
        return key
    return re.sub(r"\{(\w+)\}", lambda m: str(params[m.group(1)]) if params.get(m.group(1)) is not None else m.group(0), s)


def parse_accept_language(header: str) -> list[str]:
    """Language codes from an Accept-Language header, best first ("es-ES,es;q=0.9" -> [es, es])."""
    out = []
    for i, part in enumerate((header or "").split(",")):
        bits = part.strip().split(";")
        code = bits[0].strip().lower()
        if not code or code == "*":
            continue
        q = 1.0
        for b in bits[1:]:
            b = b.strip()
            if b.startswith("q="):
                try:
                    q = float(b[2:])
                except ValueError:
                    q = 0.0
        out.append((-q, i, code.split("-")[0]))
    return [c for _, _, c in sorted(out)]


def pick_language(request: Any = None, accept: str = "", query: str = "", cookie: str = "") -> str:
    """The language for a page: ``?lang=`` first, then the ``simbici_lang`` cookie, then the
    browser's Accept-Language; English when none of them is one we have."""
    if request is not None:
        query = request.query.get("lang", "")
        cookie = names.first(request.cookies, COOKIE, "")
        accept = request.headers.get("Accept-Language", "")
    for c in (query, cookie):
        c = (c or "").lower().split("-")[0]
        if c in LANGUAGES:
            return c
    for c in parse_accept_language(accept):
        if c in LANGUAGES:
            return c
    return DEFAULT


def current_language() -> str:
    return _current.get()


def set_language(lang: str):
    """Use ``lang`` for :func:`tr` in this task (returns a token for ``reset_language``)."""
    return _current.set(lang if lang in LANGUAGES else DEFAULT)


def reset_language(token) -> None:
    _current.reset(token)


def language_middleware():
    """aiohttp middleware: every handler runs with the language :func:`pick_language` chose, so
    pages and emails built while handling a request call ``tr(key)`` without passing it on. A
    ``?lang=`` choice is remembered in a cookie."""
    from aiohttp import web

    @web.middleware
    async def mw(request, handler):
        lang = pick_language(request)
        token = _current.set(lang)
        try:
            resp = await handler(request)
        finally:
            _current.reset(token)
        q = request.query.get("lang", "").lower().split("-")[0]
        if q in LANGUAGES and names.first(request.cookies, COOKIE) != q and isinstance(resp, web.StreamResponse) and not resp.prepared:
            resp.set_cookie(COOKIE, q, max_age=365 * 86400, samesite="Lax", httponly=True)
        return resp
    return mw


def api_error(code: str, message: str, status: int = 400, **params: Any):
    """A JSON error the browser can translate: ``errors.<code>`` in its locale files, with
    ``params`` as placeholders; ``message`` is the English text, shown when it can't."""
    from aiohttp import web
    return web.json_response({"error": message, "code": code, "params": params}, status=status)


class CodedError(Exception):
    """An exception whose message the browser can translate: ``code`` names ``errors.<code>``
    in its locale files, ``params`` fill its placeholders; ``str(e)`` stays the English text."""

    def __init__(self, message: str = "", code: str = "", **params: Any):
        super().__init__(message)
        self.code = code
        self.params = params


def error_response(e: BaseException, status: int = 400, message: Optional[str] = None):
    """The JSON error for exception ``e``: with its code and params when it has them."""
    from aiohttp import web
    msg = str(e) if message is None else message
    code = getattr(e, "code", "")
    if isinstance(code, str) and code:
        return api_error(code, msg, status, **(getattr(e, "params", None) or {}))
    return web.json_response({"error": msg}, status=status)
