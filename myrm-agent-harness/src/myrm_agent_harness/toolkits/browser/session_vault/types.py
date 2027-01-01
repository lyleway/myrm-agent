"""Data types for SessionVault module.

[INPUT]
- (none)

[OUTPUT]
- SessionEntry: Immutable record of a saved browser session.
- SessionSummary: Lightweight metadata without sensitive storage_state.
- VaultMetrics: Runtime encryption and decryption metrics for SessionVault operations.

[POS]
Data types for SessionVault module.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class SessionEntry:
    """Immutable record of a saved browser session."""

    domain: str
    origin: str | None  # the web origin the localStorage belongs to; None for a session saved without one
    storage_state: Any
    created_at: float
    expires_at: float | None

    @property
    def is_expired(self) -> bool:
        return self.expires_at is not None and time.time() > self.expires_at


@dataclass(frozen=True, slots=True)
class SessionSummary:
    """Lightweight session metadata — excludes sensitive storage_state."""

    domain: str
    created_at: float
    expires_at: float | None
    cookie_count: int
    local_storage_count: int

    @property
    def is_expired(self) -> bool:
        return self.expires_at is not None and time.time() > self.expires_at


@dataclass
class VaultMetrics:
    """Runtime encryption and decryption metrics for SessionVault operations."""

    encryption_count: int = 0
    decryption_count: int = 0
    encryption_total_ms: float = 0.0
    decryption_total_ms: float = 0.0

    @property
    def avg_encryption_ms(self) -> float:
        """Calculate average encryption time."""
        return self.encryption_total_ms / self.encryption_count if self.encryption_count > 0 else 0.0

    @property
    def avg_decryption_ms(self) -> float:
        """Calculate average decryption time."""
        return self.decryption_total_ms / self.decryption_count if self.decryption_count > 0 else 0.0
