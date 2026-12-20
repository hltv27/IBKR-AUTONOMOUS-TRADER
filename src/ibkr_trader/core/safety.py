"""Build-level safety switches.

These are code constants, not configuration. They cannot be changed through
environment variables or `.env`: enabling them requires a reviewed code change.
"""

from typing import Final

#: LIVE mode is rejected by configuration validation while this is False.
LIVE_TRADING_AVAILABLE_IN_THIS_BUILD: Final[bool] = False

#: Every execution gateway refuses to submit orders while this is False,
#: in every mode, including paper.
ORDER_SUBMISSION_AVAILABLE_IN_THIS_BUILD: Final[bool] = False

#: Exact phrase an operator must supply to reset a tripped kill switch.
KILL_SWITCH_RESET_PHRASE: Final[str] = "RESET KILL SWITCH"
