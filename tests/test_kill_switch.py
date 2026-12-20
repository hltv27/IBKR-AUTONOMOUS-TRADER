from __future__ import annotations

from pathlib import Path

import pytest

from ibkr_trader.core.safety import KILL_SWITCH_RESET_PHRASE
from ibkr_trader.risk.kill_switch import KillSwitch


def test_starts_armed(tmp_path: Path) -> None:
    assert not KillSwitch(tmp_path).is_tripped()


def test_trip_latches_and_persists_across_instances(tmp_path: Path) -> None:
    KillSwitch(tmp_path).trip("test")
    assert KillSwitch(tmp_path).is_tripped()


def test_reset_requires_exact_phrase(tmp_path: Path) -> None:
    ks = KillSwitch(tmp_path)
    ks.trip("test")
    with pytest.raises(ValueError):
        ks.reset("reset")
    assert ks.is_tripped()
    ks.reset(KILL_SWITCH_RESET_PHRASE)
    assert not ks.is_tripped()
    assert not KillSwitch(tmp_path).is_tripped()


def test_in_memory_latch_survives_failed_persistence(tmp_path: Path) -> None:
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("x", encoding="utf-8")
    ks = KillSwitch(blocker)  # sentinel parent is a file: writing must fail
    ks.trip("test")
    assert ks.is_tripped()


def test_unreadable_state_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ks = KillSwitch(tmp_path)

    def boom(self: Path) -> bool:
        raise PermissionError("denied")

    monkeypatch.setattr(Path, "exists", boom)
    assert ks.is_tripped()
