"""Latching, persistent kill switch.

* Tripping is immediate and survives process restarts (a sentinel file).
* Reset requires an explicit operator phrase; there is no automatic reset.
* Fail-closed: if the state cannot be determined, the switch reports TRIPPED.
"""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path

from ibkr_trader.core.models import utc_now
from ibkr_trader.core.safety import KILL_SWITCH_RESET_PHRASE

logger = logging.getLogger(__name__)

SENTINEL_FILENAME = "KILL_SWITCH"


class KillSwitch:
    def __init__(self, state_dir: Path) -> None:
        self._sentinel = state_dir / SENTINEL_FILENAME
        self._lock = threading.Lock()
        self._tripped_in_memory = False

    @property
    def sentinel_path(self) -> Path:
        return self._sentinel

    def is_tripped(self) -> bool:
        if self._tripped_in_memory:
            return True
        try:
            return self._sentinel.exists()
        except OSError:
            logger.error("kill switch state unreadable; treating as TRIPPED")
            return True

    def trip(self, reason: str) -> None:
        """Trip the switch. Never raises: the in-memory latch is set first."""
        with self._lock:
            self._tripped_in_memory = True
            payload = {"reason": reason, "tripped_at": utc_now().isoformat()}
            try:
                self._sentinel.parent.mkdir(parents=True, exist_ok=True)
                self._sentinel.write_text(json.dumps(payload), encoding="utf-8")
            except OSError:
                logger.exception("could not persist kill switch; in-memory latch remains set")
        logger.critical("KILL SWITCH TRIPPED", extra={"reason": reason})

    def reset(self, confirmation: str) -> None:
        if confirmation != KILL_SWITCH_RESET_PHRASE:
            raise ValueError("kill switch reset refused: confirmation phrase does not match")
        with self._lock:
            self._sentinel.unlink(missing_ok=True)
            self._tripped_in_memory = False
        logger.warning("kill switch reset by operator")
