"""Plan-time and configuration errors."""


class AverifError(Exception):
    """Base error for user-facing averif failures."""


class ConfigError(AverifError):
    """project.toml or design.toml is missing a key or has a bad value."""


class PlanError(AverifError):
    """The specification cannot be planned."""
