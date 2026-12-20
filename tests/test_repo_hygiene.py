"""Guards against committing secrets in this PUBLIC repository."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_gitignore_excludes_env_files() -> None:
    lines = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".env" in lines
    assert ".env.*" in lines
    assert "!.env.example" in lines


def test_env_example_has_no_sensitive_values() -> None:
    sensitive = re.compile(r"(ACCOUNT|PASSWORD|SECRET|TOKEN|API_KEY|USER)", re.IGNORECASE)
    for raw in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        if sensitive.search(key):
            assert value.strip() == "", f"{key} must be empty in .env.example"


@pytest.mark.skipif(shutil.which("git") is None or not (ROOT / ".git").exists(),
                    reason="not a git checkout")
def test_no_env_or_database_files_tracked() -> None:
    tracked = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True,  # noqa: S607
    ).stdout.splitlines()
    for name in tracked:
        base = Path(name).name
        assert base == ".env.example" or not base.startswith(".env"), name
        assert not base.endswith((".sqlite3", ".sqlite", ".db")), name
