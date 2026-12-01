"""CLAUDE.md non-negotiable: no em or en dashes in patient-facing text.

Patient text comes from prompts, content files, templates and fixtures, so the whole repo is
kept dash-free. Code that needs the characters builds them with chr().
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUFFIXES = {".py", ".md", ".yaml", ".yml", ".json", ".html", ".txt"}
SKIP = {".git", ".venv", "__pycache__", ".pytest_cache", ".ruff_cache"}
DASHES = (chr(0x2013), chr(0x2014))


def test_repo_has_no_em_or_en_dashes() -> None:
    offenders = []
    for path in ROOT.rglob("*"):
        if path.is_file() and path.suffix in SUFFIXES and not SKIP & set(path.parts):
            text = path.read_text(errors="ignore")
            if any(d in text for d in DASHES):
                offenders.append(str(path.relative_to(ROOT)))
    assert offenders == []
