"""Names of audit-log evidence records used by the LIVE readiness gate.

Evidence is written only by the commands that actually performed the action
(e.g. a completed paper session), never by hand.
"""

from typing import Final

EVIDENCE_CATEGORY: Final = "validation"
PAPER_CONNECTION_OK: Final = "paper_connection_ok"
PAPER_ORDER_ROUNDTRIP_OK: Final = "paper_order_roundtrip_ok"  # written by Phase 3 tooling

KILL_SWITCH_CATEGORY: Final = "kill_switch"
KILL_SWITCH_TRIPPED: Final = "tripped"
KILL_SWITCH_RESET: Final = "reset"
