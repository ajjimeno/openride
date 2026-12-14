"""Text files and subprocess output are read and written as UTF-8, on every platform.

Without ``encoding="utf-8"`` Python uses the locale's encoding: cp1252 on most Windows
machines, where a route, workout or rider name with an accent or an emoji then fails to save
or load (or comes back garbled). This walks the code and fails on every text-mode
``open()``, ``Path.read_text()``/``write_text()``, ``os.fdopen()`` and ``subprocess`` call
with ``text=True`` that doesn't say which encoding it means."""
import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHECKED = [ROOT / "openride", ROOT / "scripts", ROOT / "tests"]

SUBPROCESS = {"run", "Popen", "check_output", "check_call", "call"}


def _const(node):
    return node.value if isinstance(node, ast.Constant) else None


def _kw(call, name):
    return next((k.value for k in call.keywords if k.arg == name), None)


def _problem(call: ast.Call):
    f = call.func
    name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None
    has_encoding = _kw(call, "encoding") is not None or any(k.arg is None for k in call.keywords)
    if has_encoding:
        return None
    if name in ("read_text", "write_text") and isinstance(f, ast.Attribute):
        return f"{name}() without encoding"
    if name == "open" or name == "fdopen":
        # builtins.open(path, mode), io.open, os.fdopen(fd, mode), Path.open(mode)
        if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id == "os" and name == "open":
            return None                                         # os.open: a file descriptor, no text
        is_path_open = isinstance(f, ast.Attribute) and not (isinstance(f.value, ast.Name) and f.value.id in ("io", "os"))
        mode_pos = 0 if is_path_open else 1
        mode = _kw(call, "mode")
        if mode is None and len(call.args) > mode_pos:
            mode = call.args[mode_pos]
        m = "r" if mode is None else _const(mode)
        if not isinstance(m, str) or not re.fullmatch(r"[rwxabt+]{1,3}", m):
            return None                                         # a mode we can't see (or a zip member's name): not judged
        if "b" in m:
            return None
        return f"{name}(mode {m!r}) without encoding"
    if name in SUBPROCESS and isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id == "subprocess":
        text = _kw(call, "text") or _kw(call, "universal_newlines")
        if text is not None and _const(text) is not False:
            return f"subprocess.{name}(text=True) without encoding"
    return None


def problems():
    out = []
    for base in CHECKED:
        for p in sorted(base.rglob("*.py")):
            tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    why = _problem(node)
                    if why:
                        out.append(f"{p.relative_to(ROOT)}:{node.lineno}: {why}")
    return out


def test_text_io_says_utf8():
    found = problems()
    assert not found, "pass encoding=\"utf-8\":\n" + "\n".join(found)


def test_the_checker_catches_what_it_should():
    bad = ["open(p)", "open(p, 'w')", "p.read_text()", "p.write_text(s)", "os.fdopen(fd, 'w')", "p.open('a')",
           "subprocess.run(c, text=True)", "subprocess.check_output(c, universal_newlines=True)"]
    good = ["open(p, 'rb')", "open(p, encoding='utf-8')", "p.read_text(encoding='utf-8')", "os.open(p, 0)",
            "p.read_bytes()", "subprocess.run(c)", "subprocess.run(c, text=True, encoding='utf-8')",
            "os.fdopen(fd, 'wb')", "p.open('rb')", "zipfile.ZipFile(p).open('data.json')", "zf.open(name)"]
    for src in bad:
        assert _problem(ast.parse(src).body[0].value), src
    for src in good:
        assert not _problem(ast.parse(src).body[0].value), src
