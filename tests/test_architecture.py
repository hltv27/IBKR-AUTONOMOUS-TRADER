"""Import-boundary rules that make the safety architecture structural.

* Strategies and intelligence (including any LLM code) cannot import execution
  or broker code, so they cannot place orders.
* The Risk Engine cannot import any signal source, so signals cannot alter it.
* Core depends on nothing else in the project.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

PKG_ROOT = Path(__file__).resolve().parents[1] / "src" / "ibkr_trader"

FORBIDDEN: dict[str, set[str]] = {
    "strategies": {"execution", "broker", "risk", "database", "app"},
    "intelligence": {"execution", "broker", "risk", "strategies", "database", "app"},
    "risk": {"strategies", "intelligence", "execution", "broker", "portfolio", "app"},
    "core": {"app", "broker", "strategies", "intelligence", "risk", "portfolio",
             "execution", "dashboard", "database", "monitoring"},
    "execution": {"strategies", "intelligence"},
    "broker": {"strategies", "intelligence", "execution"},
}


def imported_subpackages(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                raise AssertionError(f"relative import in {path}; use absolute imports")
            names = [node.module or ""]
        for name in names:
            parts = name.split(".")
            if parts[0] == "ibkr_trader" and len(parts) > 1:
                found.add(parts[1])
    return found


@pytest.mark.parametrize("package", sorted(FORBIDDEN))
def test_import_boundaries(package: str) -> None:
    files = list((PKG_ROOT / package).rglob("*.py"))
    assert files, f"no source files found for {package}"
    for file in files:
        bad = imported_subpackages(file) & FORBIDDEN[package]
        assert not bad, f"{file.relative_to(PKG_ROOT)} imports forbidden {sorted(bad)}"


def test_no_dynamic_import_tricks_in_signal_layers() -> None:
    for package in ("strategies", "intelligence"):
        for file in (PKG_ROOT / package).rglob("*.py"):
            text = file.read_text(encoding="utf-8")
            for token in ("importlib", "__import__", "exec(", "eval("):
                assert token not in text, f"{file.name} uses {token}"


def test_only_risk_engine_constructs_approved_orders() -> None:
    for file in PKG_ROOT.rglob("*.py"):
        if file.name == "engine.py" and file.parent.name == "risk":
            continue
        assert "ApprovedOrder(" not in file.read_text(encoding="utf-8"), file
