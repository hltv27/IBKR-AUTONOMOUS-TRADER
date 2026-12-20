"""Project-wide exception hierarchy."""


class TraderError(Exception):
    """Base class for all project errors."""


class ConfigurationError(TraderError):
    """Invalid or unsafe configuration."""


class SafetyViolationError(TraderError):
    """An action was attempted that the safety architecture forbids."""


class OrderSubmissionDisabledError(SafetyViolationError):
    """Order submission is disabled in this build or mode."""


class KillSwitchTrippedError(SafetyViolationError):
    """The kill switch is tripped; no new risk may be taken."""


class BrokerConnectionError(TraderError):
    """The broker connection could not be established or was lost."""


class LiveAccountDetectedError(SafetyViolationError):
    """The broker session exposes a non-paper account. The session is closed at once."""


class AccountMismatchError(SafetyViolationError):
    """The configured account id is not among the accounts the session manages."""
