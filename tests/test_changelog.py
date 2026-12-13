"""The changelog rules: every fragment is valid, and a branch that changes shipped code adds one."""
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("changelog", ROOT / "scripts" / "changelog.py")
changelog = importlib.util.module_from_spec(spec)
sys.modules["changelog"] = changelog
spec.loader.exec_module(changelog)


def test_every_fragment_is_valid():
    assert changelog.validate() == []


def test_this_branch_has_a_changelog_fragment():
    problem = changelog.branch_needs_fragment()
    assert problem is None, problem


def test_changelog_has_an_unreleased_note_and_versions():
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert text.startswith("# Changelog")
    assert "## [0.2.0]" in text


def _frag(tmp_path, name, text):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


def test_parse_accepts_a_good_fragment(tmp_path):
    p = _frag(tmp_path, "x.md", "---\ntype: fixed\n---\n- A ride is saved even if the summary fails.\n"
              "- Strava errors are shown\n  instead of stopping the upload.\n")
    kind, bullets = changelog.parse(p)
    assert kind == "fixed"
    assert bullets == ["A ride is saved even if the summary fails.",
                       "Strava errors are shown instead of stopping the upload."]


@pytest.mark.parametrize("text", [
    "- no front matter at all here\n",
    "---\ntype: improved\n---\n- Not a known type of change.\n",
    "---\ntype: added\n---\nA paragraph instead of bullets.\n",
    "---\ntype: added\n---\n- short\n",
    "---\ntype: added\n---\n",
])
def test_parse_rejects_bad_fragments(tmp_path, text):
    with pytest.raises(ValueError):
        changelog.parse(_frag(tmp_path, "bad.md", text))


def test_render_orders_sections():
    out = changelog.render("1.2.3", "2026-12-12", {"fixed": ["B fixed thing."], "security": ["A fix."],
                                                   "added": ["C new thing."]})
    assert out.index("### Security") < out.index("### Added") < out.index("### Fixed")
    assert out.startswith("## [1.2.3] - 2026-12-12")
