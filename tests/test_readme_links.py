"""Every `#anchor` link in README.md and docs/*.md points at a heading that exists, by
GitHub's rules for heading anchors; every relative link to a file points at a file."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DOCS = [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]
LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)|<a\s[^>]*href=\"([^\"]+)\"|<img\s[^>]*src=\"([^\"]+)\"")


def slug(heading: str) -> str:
    """GitHub's anchor for a heading: the text without markup, lower case, anything but
    letters, digits, spaces, hyphens and underscores dropped, spaces turned into hyphens."""
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", heading)      # links and images: their text
    text = re.sub(r"<[^>]+>", "", text)                              # inline HTML
    text = text.replace("`", "").replace("*", "")
    text = text.strip().lower()
    text = "".join(c for c in text if c.isalnum() or c in " -_")
    return text.replace(" ", "-")


def strip_code(text: str) -> str:
    """The text outside fenced code blocks and inline code."""
    text = re.sub(r"^```.*?^```", "", text, flags=re.S | re.M)
    return re.sub(r"`[^`\n]*`", "", text)


def anchors(path: Path) -> set[str]:
    seen: dict[str, int] = {}
    out = set()
    for line in strip_code(path.read_text(encoding="utf-8")).splitlines():
        m = re.match(r"^(#{1,6})\s+(.*?)\s*#*\s*$", line)
        if not m:
            continue
        base = slug(m.group(2))
        n = seen.get(base, 0)
        seen[base] = n + 1
        out.add(base if n == 0 else f"{base}-{n}")
    return out


def links(path: Path) -> list[str]:
    return [next(g for g in m.groups() if g) for m in LINK.finditer(strip_code(path.read_text(encoding="utf-8")))]


def test_slug_rules():
    assert slug("Install & first ride") == "install--first-ride"
    assert slug("Handlebar controllers (Zwift Ride / Play / Click)") == "handlebar-controllers-zwift-ride--play--click"
    assert slug("Strava and intervals.icu") == "strava-and-intervalsicu"
    assert slug("ANT+") == "ant"
    assert slug("Your own 3D rider model (optional)") == "your-own-3d-rider-model-optional"
    assert slug("Route builder, links and famous climbs") == "route-builder-links-and-famous-climbs"


@pytest.mark.parametrize("doc", DOCS, ids=lambda p: str(p.relative_to(ROOT)))
def test_links_resolve(doc: Path):
    bad = []
    for target in links(doc):
        if re.match(r"^[a-z]+:", target):       # http(s), mailto: not checked here
            continue
        file, _, anchor = target.partition("#")
        dest = (doc.parent / file).resolve() if file else doc
        if not dest.exists():
            bad.append(f"{target}: no such file")
            continue
        if anchor and dest.suffix == ".md" and anchor not in anchors(dest):
            bad.append(f"{target}: no heading with that anchor in {dest.relative_to(ROOT)}")
    assert not bad, f"broken links in {doc.relative_to(ROOT)}:\n  " + "\n  ".join(bad)


def test_readme_has_a_table_of_contents():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "## Contents" in text
    toc = text.split("## Contents", 1)[1].split("\n## ", 1)[0]
    for top in re.findall(r"^## (.+)$", text, flags=re.M):
        if top != "Contents":
            assert f"(#{slug(top)})" in toc, f"README section {top!r} is not in the table of contents"
