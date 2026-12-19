"""Which trees grow where: simbici/web/trees.js under node (tests/js/trees.test.mjs)."""
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_tree_kinds_js_under_node():
    r = subprocess.run(["node", str(ROOT / "tests/js/trees.test.mjs")], capture_output=True, text=True,
                       timeout=120, encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "ok: shapes" in r.stdout
