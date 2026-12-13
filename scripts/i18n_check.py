"""Keeps the translations complete.

  python scripts/i18n_check.py            # report; exit status 1 when something must be fixed
  python scripts/i18n_check.py --json     # the same as JSON (used by tests/test_i18n.py)

Two sets of locale files are checked, each against the code that uses it:

  * the browser UI: openride/web/locales/<lang>.json, used by t('key'), tOr('key', ...) and
    data-i18n*="key" attributes in openride/web/**/*.js and *.html;
  * the servers' pages and emails: openride/locales/<lang>.json, used by tr("key") in Python.
    API errors made with api_error("code", ...) need errors.<code> in the browser's files.

Errors (the exit status and the pytest test fail on them):
  missing        a key used in the code is not in en.json
  untranslated   a key of en.json is missing from another language
  obsolete       a language has a key en.json no longer has
  placeholders   a translation's {placeholders} differ from English
  markup         a translation's HTML tags differ from English
  plural         English has plural forms and the translation not (or the other way round)
  hardcoded      UI code shows English text that does not go through t(): a likely string
                 that was added without a key. Real false positives go in
                 scripts/i18n_allowlist.txt.
Only the browser UI (openride/web) is scanned for hard-coded text: docs, README, CHANGELOG.md
and the changes/*.md fragments are English documentation, not UI strings.
Warnings (reported, not failing):
  unused         a key of en.json no code uses (dynamic keys t(`prefix.${x}`) count their whole
                 prefix as used)
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import re
import sys
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLURAL_FORMS = {"zero", "one", "two", "few", "many", "other"}

WEB = "openride/web"
WEB_LOCALES = "openride/web/locales"
SERVER_LOCALES = "openride/locales"
WEB_SKIP = ("vendor/", "locales/", "i18n.js")
INTERNAL_KEYS = {"errors.unknown"}       # used by i18n.js itself (errorText), which is not scanned
ALLOWLIST = "scripts/i18n_allowlist.txt"

# Words that are the same in every language here: units, acronyms, brands, keys.
TECH = {
    "w", "kw", "km", "kg", "m", "cm", "mm", "min", "s", "h", "rpm", "bpm", "dbm", "kj", "kcal", "hz", "fps",
    "tss", "np", "if", "ftp", "erg", "hr", "gpx", "tcx", "zwo", "fit", "cda", "crr", "vo2", "max", "wkg",
    "openride", "strava", "zwift", "intervals", "icu", "mapillary", "google", "bing", "esri", "cesium", "ion",
    "osm", "openstreetmap", "garmin", "trainingpeaks", "wahoo", "kickr", "tacx", "elite", "saris", "qr",
    "ok", "id", "url", "api", "fw", "ant", "ble", "ftms", "esc", "space", "pgup", "pgdn", "shift", "ctrl", "alt",
    "tab", "enter", "kom", "qom", "gps", "ui", "css", "html", "json", "zip", "xml", "x", "vs",
}


# --------------------------------------------------------------- locales --
def flatten(d: dict, prefix: str = "") -> dict:
    """{key: str | {form: str}} for every leaf (plurals stay objects)."""
    out = {}
    for k, v in d.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict) and "other" in v and set(v) <= PLURAL_FORMS:
            out[key] = v
        elif isinstance(v, dict):
            out.update(flatten(v, key + "."))
        else:
            out[key] = v
    return out


def load_locales(folder: Path) -> dict[str, dict]:
    out = {}
    for p in sorted(folder.glob("*.json")):
        out[p.stem] = flatten(json.loads(p.read_text(encoding="utf-8")))
    return out


PH = re.compile(r"\{(\w+)\}")
TAG = re.compile(r"</?([a-zA-Z][a-zA-Z0-9]*)\b")


def _strings(v) -> list[str]:
    return list(v.values()) if isinstance(v, dict) else [v]


def compare_locales(locales: dict[str, dict], where: str) -> list[dict]:
    errs = []
    en = locales.get("en", {})
    for lang, d in locales.items():
        if lang == "en":
            continue
        f = f"{where}/{lang}.json"
        for key, v in en.items():
            if key not in d:
                errs.append({"kind": "untranslated", "file": f, "key": key})
                continue
            tv = d[key]
            if isinstance(v, dict) != isinstance(tv, dict):
                errs.append({"kind": "plural", "file": f, "key": key})
                continue
            ph_en = set().union(*(set(PH.findall(s)) for s in _strings(v) if isinstance(s, str)))
            ph_tr = set().union(*(set(PH.findall(s)) for s in _strings(tv) if isinstance(s, str)))
            if isinstance(v, dict):          # a plural form may leave the count out ("one lap")
                ph_en.discard("count"), ph_tr.discard("count")
            if ph_en != ph_tr:
                errs.append({"kind": "placeholders", "file": f, "key": key,
                             "detail": f"en {sorted(ph_en)} vs {lang} {sorted(ph_tr)}"})
            tags_en = Counter(TAG.findall(" ".join(s for s in _strings(v) if isinstance(s, str))))
            tags_tr = Counter(TAG.findall(" ".join(s for s in _strings(tv) if isinstance(s, str))))
            if isinstance(v, dict):
                n_en, n_tr = len(v), len(tv)
                tags_en = Counter({k: c / n_en for k, c in tags_en.items()})
                tags_tr = Counter({k: c / n_tr for k, c in tags_tr.items()})
            if set(tags_en) != set(tags_tr):
                errs.append({"kind": "markup", "file": f, "key": key,
                             "detail": f"en {sorted(tags_en)} vs {lang} {sorted(tags_tr)}"})
        for key in d:
            if key not in en:
                errs.append({"kind": "obsolete", "file": f, "key": key})
    return errs


# ------------------------------------------------------------ key usage --
JS_KEY = re.compile(r"""(?<![.\w$])(?:t|tOr|has)\(\s*(['"`])([A-Za-z0-9_.\-]+)\1""")
JS_PREFIX = re.compile(r"""(?<![.\w$])(?:t|tOr|has)\(\s*(?:`([A-Za-z0-9_.\-]*)\$\{|(['"])([A-Za-z0-9_.\-]*)\2\s*\+)""")
ATTR_KEY = re.compile(r"""data-i18n(?:-html|-title|-placeholder|-aria-label)?=(?:\\?["'])([A-Za-z0-9_.\-]+)""")
# tr(), and the accounts pages' shorthands h() / s() (tr + escaping), with a dotted key
PY_KEY = re.compile(r"""(?<![.\w])(?:tr|h|s)\(\s*f?(['"])([a-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_\-]+)+)\1""")
PY_PREFIX = re.compile(r"""(?<![.\w])(?:tr|h|s)\(\s*f(['"])([a-z][\w\-]*\.[A-Za-z0-9_.\-]*)\{""")
# Python calls that carry an API error code (errors.<code> in the browser's locale files), and
# which positional argument it is (openride/i18n.py: api_error, CodedError and its subclasses;
# RaceError; workout_editor.validate's err).
PY_CODE_CALLS = {"api_error": 0, "RaceError": 2, "err": 2, "CodedError": 1, "RouteError": 1, "RoutingError": 1,
                 "BadPoint": 1, "LinkError": 1, "UploadError": 1}
PY_CODE_CALL = re.compile(r"\b(" + "|".join(PY_CODE_CALLS) + r")\(")


def py_call_args(text: str, start: int) -> list[str]:
    """The top-level positional argument texts of the call whose '(' is at text[start - 1]."""
    args, depth, i, cur, q = [], 0, start, [], None
    while i < len(text):
        c = text[i]
        if q:
            cur.append(c)
            if c == "\\":
                cur.append(text[i + 1:i + 2]); i += 2; continue
            if c == q:
                q = None
        elif c in "'\"":
            q = c; cur.append(c)
        elif c in "([{":
            depth += 1; cur.append(c)
        elif c in ")]}":
            if depth == 0:
                args.append("".join(cur).strip())
                break
            depth -= 1; cur.append(c)
        elif c == "," and depth == 0:
            args.append("".join(cur).strip()); cur = []
        else:
            cur.append(c)
        i += 1
    return [a for a in args if a and not re.match(r"\*|\w+\s*=(?!=)", a)]


def py_error_codes(text: str):
    """(code or None, prefix or None, offset) for each error code given to PY_CODE_CALLS."""
    for m in PY_CODE_CALL.finditer(text):
        args = py_call_args(text, m.end())
        n = PY_CODE_CALLS[m.group(1)]
        if len(args) <= n:
            continue
        a = args[n]
        lit = re.fullmatch(r"""(['"])([a-z0-9_]+)\1""", a)
        pre = re.fullmatch(r"""f(['"])([a-z0-9_]*)\{.*""", a, re.S)
        if lit:
            yield lit.group(2), None, m.start()
        elif pre:
            yield None, pre.group(2), m.start()
LITERAL_KEY = re.compile(r"""(['"`])([a-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_\-]+)+)\1""")


def web_files(root: Path, kind: str) -> list[Path]:
    out = []
    for p in sorted((root / WEB).rglob(f"*.{kind}")):
        rel = p.relative_to(root / WEB).as_posix()
        if any(rel.startswith(s) or rel == s for s in WEB_SKIP):
            continue
        out.append(p)
    return out


def py_files(root: Path) -> list[Path]:
    return [p for p in sorted((root / "openride").rglob("*.py")) if p.name != "i18n.py"]


def line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def collect_usage(root: Path):
    web_used, web_prefixes, web_literals = {}, set(), set()
    for p in web_files(root, "js") + web_files(root, "html"):
        text = p.read_text(encoding="utf-8")
        rel = p.relative_to(root).as_posix()
        for m in JS_KEY.finditer(text):
            web_used.setdefault(m.group(2), f"{rel}:{line_of(text, m.start())}")
        for m in ATTR_KEY.finditer(text):
            web_used.setdefault(m.group(1), f"{rel}:{line_of(text, m.start())}")
        for m in JS_PREFIX.finditer(text):
            web_prefixes.add(m.group(1) if m.group(1) is not None else m.group(3))
        for m in LITERAL_KEY.finditer(text):
            web_literals.add(m.group(2))
    srv_used, srv_prefixes = {}, set()
    for p in py_files(root):
        text = p.read_text(encoding="utf-8")
        rel = p.relative_to(root).as_posix()
        for m in PY_KEY.finditer(text):
            if "{" not in m.group(2):
                srv_used.setdefault(m.group(2), f"{rel}:{line_of(text, m.start())}")
        for m in PY_PREFIX.finditer(text):
            srv_prefixes.add(m.group(2))
        for code, prefix, pos in py_error_codes(text):
            if code:
                web_used.setdefault(f"errors.{code}", f"{rel}:{line_of(text, pos)}")
            else:
                web_prefixes.add(f"errors.{prefix}")
        for m in LITERAL_KEY.finditer(text):
            web_literals.add(m.group(2))
    return web_used, web_prefixes, web_literals, srv_used, srv_prefixes


# ------------------------------------------------------- hard-coded text --
WORD = re.compile(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ'’]*")
SINK = re.compile(
    r"(?:\.(?:textContent|innerText|innerHTML|outerHTML|title|placeholder|label|alt)\s*\+?=|"
    r"\b(?:toast|confirm|alert|prompt|fillText|strokeText|say|status|setStatus|showError|flash)\s*\(|"
    r"setAttribute\(\s*['\"](?:title|aria-label|placeholder|alt)['\"]\s*,|new Option\(|"
    r"\.(?:append|prepend|before|after|insertAdjacentText)\(|"
    r"\b(?:title|label|hint|text|desc|help|tip|message|msg|caption|heading|placeholder|confirm)\s*:)\s*[^;]*$")
NOT_UI = re.compile(r"(?:console\.\w+|querySelector(?:All)?|\$\$?|addEventListener|removeEventListener|fetch|"
                    r"classList\.\w+|getItem|setItem|removeItem|getElementById|closest|matches|import|"
                    r"new (?:Error|TypeError|RangeError|RegExp|URL|Worker|WebSocket)|throw\b.*|"
                    r"getContext|createElement|send|postMessage|setProperty|style\.\w+\s*=|"
                    r"Intl\.\w+|toLocale\w+|data(?:set)?\.\w+\s*={1,3}|==+|!==?)\s*\(?\s*$")

CODE = re.compile(r"#include|\b(?:vec[234]|uniform|varying|gl_\w+|void main)\b")
DIRECT_SINK = re.compile(r"(?:textContent|innerText|title|placeholder|label)\s*=\s*$|\b(?:toast|confirm|alert|prompt)\(\s*$")


def is_prose(s: str) -> bool:
    """Text a person reads: some word that is not a unit / acronym / brand."""
    s = re.sub(r"&[a-z#0-9]+;", " ", s)
    s = re.sub(r"\{…\}", " ", s)
    words = [w for w in WORD.findall(s) if w.lower().strip("'’") not in TECH]
    return any(len(w) >= 2 for w in words)


def sentence_like(s: str) -> bool:
    """A plain string that reads as a sentence or label even outside an obvious sink."""
    st = s.strip()
    if not st or not is_prose(st):
        return False
    if re.fullmatch(r"[\w.\-/:#?=&%{}…]+", st) and " " not in st:
        return False   # identifiers, keys, paths, urls, selectors
    if re.search(r"[{};]\s*$|^[.#\[]|^\w+\s*:\s*[^ ]|=>|\(\)|^on\w+$", st):
        return False   # css, code
    return bool(re.match(r"[A-ZÀ-Þ¿¡]", st) and " " in st) or bool(re.search(r"[.…?!:]$", st) and " " in st)


def js_literals(text: str):
    """(start, end, kind, value) for each string literal outside comments. Template
    literals have their ${...} parts replaced by {…}. Nested templates inside ${} are found
    too."""
    out = []
    i, n = 0, len(text)
    prev_sig = ""        # last significant character, to tell a regex from a division

    def scan_template(i):
        # text[i] == '`'; returns (end_index_after, value)
        j, buf = i + 1, []
        while j < n:
            c = text[j]
            if c == "\\":
                buf.append(text[j:j + 2]); j += 2; continue
            if c == "`":
                return j + 1, "".join(buf)
            if c == "$" and j + 1 < n and text[j + 1] == "{":
                depth, k = 1, j + 2
                start_expr = k
                nested = []
                while k < n and depth:
                    ch = text[k]
                    if ch in "'\"":
                        k = skip_quote(k)
                        continue
                    if ch == "`":
                        e, v = scan_template(k)
                        out.append((k, e, "template", v))
                        nested.append((k, e))
                        k = e
                        continue
                    if ch == "{":
                        depth += 1
                    elif ch == "}":
                        depth -= 1
                    k += 1
                inner = text[start_expr:k - 1]
                for a, b in nested:   # quotes inside a nested template are that template's
                    inner = inner[:a - start_expr] + " " * (b - a) + inner[b - start_expr:]
                for m in re.finditer(r"(['\"])((?:\\.|(?!\1).)*)\1", inner):
                    out.append((start_expr + m.start(), start_expr + m.end(), "string", m.group(2)))
                buf.append("{…}")
                j = k
                continue
            buf.append(c); j += 1
        return n, "".join(buf)

    def skip_quote(k):
        q = text[k]; k += 1
        while k < n and text[k] != q and text[k] != "\n":
            k += 2 if text[k] == "\\" else 1
        return k + 1

    while i < n:
        c = text[i]
        if c == "/" and text[i + 1:i + 2] == "/":
            i = text.find("\n", i)
            i = n if i < 0 else i
            continue
        if c == "/" and text[i + 1:i + 2] == "*":
            e = text.find("*/", i + 2)
            i = n if e < 0 else e + 2
            continue
        if c == "/" and (prev_sig in "(,=:[!&|?{};+-*%<>~^" or prev_sig == "" or re.search(r"\b(?:return|typeof|case|in|of)\s*$", text[max(0, i - 8):i])):
            j = i + 1
            in_class = False
            while j < n and text[j] != "\n":
                ch = text[j]
                if ch == "\\":
                    j += 2; continue
                if ch == "[":
                    in_class = True
                elif ch == "]":
                    in_class = False
                elif ch == "/" and not in_class:
                    break
                j += 1
            i = j + 1
            prev_sig = ")"
            continue
        if c in "'\"":
            e = skip_quote(i)
            out.append((i, e, "string", text[i + 1:e - 1]))
            i = e
            prev_sig = ")"
            continue
        if c == "`":
            e, v = scan_template(i)
            out.append((i, e, "template", v))
            i = e
            prev_sig = ")"
            continue
        if not c.isspace():
            prev_sig = c if not (c.isalnum() or c in "_$") else "a"
        i += 1
    return out


class _TextNodes(HTMLParser):
    """Text nodes and translatable attributes of an HTML fragment, minus what data-i18n*
    already covers."""
    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}

    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.stack, self.found = [], []

    def covered(self):
        return any(a.get("data-i18n") is not None or a.get("data-i18n-html") is not None
                   or "data-i18n-skip" in a or t in ("script", "style")
                   for t, a in self.stack)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        for attr in ("title", "placeholder", "aria-label", "alt"):
            v = a.get(attr)
            if v and f"data-i18n-{attr}" not in a and "data-i18n-skip" not in a and not any("data-i18n-skip" in x for _, x in self.stack):
                self.found.append((self.getpos()[0], f'{attr}="{v}"', v))
        if tag not in self.VOID:
            self.stack.append((tag, a))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID and self.stack:
            self.stack.pop()

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        if data.strip() and not self.covered():
            self.found.append((self.getpos()[0], data.strip(), data))

    def handle_entityref(self, name):
        pass


def html_texts(fragment: str):
    p = _TextNodes()
    try:
        p.feed(fragment)
        p.close()
    except Exception:   # noqa: BLE001 - a fragment cut by ${...}; take what was found
        pass
    return p.found


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def load_allowlist(root: Path) -> list[tuple[str, str]]:
    p = root / ALLOWLIST
    out = []
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            glob, _, text = line.partition(" :: ")
            out.append((glob.strip(), norm(text)))
    return out


def allowed(allow, rel: str, text: str) -> bool:
    t = norm(text)
    return any(fnmatch.fnmatch(rel, g) and (t == a or (a.endswith("*") and t.startswith(a[:-1]))) for g, a in allow)


def find_hardcoded(root: Path, keys: frozenset = frozenset()) -> list[dict]:
    allow = load_allowlist(root)
    found = []

    def add(rel, line, text):
        text = norm(text)
        if text in keys:     # a key picked in an expression: t(x ? 'a.b' : 'a.c')
            return
        if not allowed(allow, rel, text):
            found.append({"kind": "hardcoded", "file": rel, "line": line, "text": text})

    for p in web_files(root, "html"):
        rel = p.relative_to(root).as_posix()
        for line, label, value in html_texts(p.read_text(encoding="utf-8")):
            if is_prose(value):
                add(rel, line, label)
    for p in web_files(root, "js"):
        rel = p.relative_to(root).as_posix()
        text = p.read_text(encoding="utf-8")
        for start, end, kind, value in js_literals(text):
            line = line_of(text, start)
            ls = text.rfind("\n", 0, start) + 1
            before = text[ls:start]
            if before.strip()[:1] in ("?", ":", "+", "|", "&") or not before.strip():   # a continued expression
                pl = text.rfind("\n", 0, max(0, ls - 1)) + 1
                before = text[pl:start]
            if NOT_UI.search(before) or re.search(r"(?<![.\w$])(?:t|tOr|has)\(\s*$", before):
                continue
            if CODE.search(value):
                continue
            if re.fullmatch(r"[a-z]+", value.strip()) and not DIRECT_SINK.search(before):
                continue   # class names, states, attribute values inside a template
            if "<" in value and re.search(r"<[a-zA-Z/!]", value):
                for off, label, v in html_texts(value):
                    if is_prose(v.replace("{…}", " ")):
                        add(rel, line + off - 1, label)
                continue
            if SINK.search(before):
                if is_prose(value.replace("{…}", " ")):
                    add(rel, line, value)
            elif sentence_like(value.replace("{…}", " x ")):
                add(rel, line, value)
    return found


# ------------------------------------------------------------------ main --
def under(prefixes, key: str) -> bool:
    return any(p and key.startswith(p) for p in prefixes)


def check(root: Path = ROOT) -> dict:
    web_loc = load_locales(root / WEB_LOCALES)
    srv_loc = load_locales(root / SERVER_LOCALES)
    errors, warnings = [], []
    errors += compare_locales(web_loc, WEB_LOCALES)
    errors += compare_locales(srv_loc, SERVER_LOCALES)
    web_used, web_prefixes, literals, srv_used, srv_prefixes = collect_usage(root)
    en_web, en_srv = web_loc.get("en", {}), srv_loc.get("en", {})
    for key, where in sorted(web_used.items()):
        if key not in en_web:
            errors.append({"kind": "missing", "file": f"{WEB_LOCALES}/en.json", "key": key, "where": where})
    for key, where in sorted(srv_used.items()):
        if key not in en_srv:
            errors.append({"kind": "missing", "file": f"{SERVER_LOCALES}/en.json", "key": key, "where": where})
    for key in en_web:
        if key not in web_used and key not in literals and not under(web_prefixes, key) and key not in INTERNAL_KEYS:
            warnings.append({"kind": "unused", "file": f"{WEB_LOCALES}/en.json", "key": key})
    for key in en_srv:
        if key not in srv_used and key not in literals and not under(srv_prefixes, key):
            warnings.append({"kind": "unused", "file": f"{SERVER_LOCALES}/en.json", "key": key})
    errors += find_hardcoded(root, frozenset(en_web))
    counts = {"web_keys": len(en_web), "server_keys": len(en_srv),
              "languages": sorted(set(web_loc) | set(srv_loc))}
    return {"errors": errors, "warnings": warnings, "counts": counts}


def describe(e: dict) -> str:
    if e["kind"] == "hardcoded":
        return f"{e['file']}:{e['line']}: hard-coded text: {e['text']!r}"
    s = f"{e['file']}: {e['kind']}: {e['key']}"
    if e.get("where"):
        s += f" (used at {e['where']})"
    if e.get("detail"):
        s += f" ({e['detail']})"
    return s


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", type=Path, default=ROOT)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--quiet", action="store_true", help="don't list unused keys")
    a = ap.parse_args(argv)
    res = check(a.root)
    if a.json:
        print(json.dumps(res, indent=1, ensure_ascii=False))
        return 1 if res["errors"] else 0
    c = res["counts"]
    print(f"i18n: {c['web_keys']} browser keys, {c['server_keys']} server keys; languages: {', '.join(c['languages'])}")
    if not a.quiet:
        for w in res["warnings"]:
            print("warning: " + describe(w))
    for e in res["errors"]:
        print("error: " + describe(e))
    by = Counter(e["kind"] for e in res["errors"])
    if res["errors"]:
        print("FAILED: " + ", ".join(f"{n} {k}" for k, n in sorted(by.items())))
        print("Add the keys to every locale file (see CONTRIBUTING.md, Translations), or a real false "
              f"positive to {ALLOWLIST}.")
        return 1
    print(f"OK ({len(res['warnings'])} warnings)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
