"""Runs scripts/smoke_browser.py (headless Chrome) when OPENRIDE_BROWSER_TEST=1.

Slow (~1 min) and needs Chrome, so it's opt-in locally; CI runs it on Linux.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from smoke_browser import find_chrome  # noqa: E402


@pytest.mark.skipif(os.environ.get("OPENRIDE_BROWSER_TEST") != "1", reason="set OPENRIDE_BROWSER_TEST=1 to run")
def test_browser_smoke():
    if not find_chrome(None):
        pytest.skip("Chrome not found")
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "smoke_browser.py")], cwd=ROOT,
                       capture_output=True, text=True, timeout=600, encoding="utf-8")
    print(r.stdout[-4000:], r.stderr[-4000:])
    assert r.returncode == 0, r.stdout[-2000:]
