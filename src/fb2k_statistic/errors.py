"""Exception hierarchy for the collector."""

from __future__ import annotations


class Fb2kStatisticError(Exception):
    """Base class for all application errors."""


class ConfigError(Fb2kStatisticError):
    """Configuration is missing or invalid."""


class BeefwebError(Fb2kStatisticError):
    """The beefweb API returned an unexpected response."""


class BeefwebAuthError(BeefwebError):
    """beefweb rejected the configured credentials."""


class MigrationError(Fb2kStatisticError):
    """Legacy data could not be migrated or failed verification."""


class MaintenanceError(Fb2kStatisticError):
    """An identity operation would corrupt or lose data."""


class LockError(Fb2kStatisticError):
    """Another collector instance already owns the database."""


class BackupError(Fb2kStatisticError):
    """A consistent database backup could not be created or verified."""
