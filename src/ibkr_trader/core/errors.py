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
