"""Credential vault for storing and resolving passwords and TOTP seeds in memory.

[INPUT]
- core.security.credential_binding::CredentialBinding (POS: the web origin and desktop app a credential may be filled into)

[OUTPUT]
- CredentialVault: In-memory secure credential storage and resolver.
- CredentialEntry: Single vault entry (password and/or TOTP seed, and its binding).
- get_global_credential_vault: Process-wide vault singleton.

[POS]
Foundational security primitive in core/security/. Server populates decrypted
credentials with their bindings; toolkits (browser, computer_use) check the binding
of a label before they resolve it at injection time so secrets never enter LLM context.
"""

import base64
import hashlib
import hmac
import struct
import time
from dataclasses import dataclass, field

from myrm_agent_harness.core.security.credential_binding import CredentialBinding


@dataclass(frozen=True, slots=True)
class CredentialEntry:
    """A credential containing a password and/or TOTP seed, and the only places it may be filled."""

    label: str
    binding: CredentialBinding
    # Kept out of repr, so a logged or printed entry never shows a secret.
    password: str | None = field(default=None, repr=False)
    totp_seed: str | None = field(default=None, repr=False)


class CredentialVault:
    """In-memory secure credential storage and resolver.

    This vault is populated by the Server layer (which decrypts the credentials
    from the database) and is used by toolkits to resolve labels into actual
    passwords or TOTP tokens during execution.
    """

    def __init__(self) -> None:
        self._credentials: dict[str, CredentialEntry] = {}

    def add_credential(
        self,
        label: str,
        *,
        binding: CredentialBinding,
        password: str | None = None,
        totp_seed: str | None = None,
    ) -> None:
        """Add a credential to the in-memory vault; an unbound credential is never filled."""
        self._credentials[label] = CredentialEntry(label=label, password=password, totp_seed=totp_seed, binding=binding)

    def remove_credential(self, label: str) -> None:
        """Remove a credential from the vault."""
        self._credentials.pop(label, None)

    def clear(self) -> None:
        """Clear all credentials from memory."""
        self._credentials.clear()

    def binding_of(self, label: str) -> CredentialBinding | None:
        """Where the credential may be filled, or None when no credential has this label."""
        entry = self._credentials.get(label)
        return entry.binding if entry is not None else None

    def bound_origins(self) -> frozenset[str]:
        """The web origins a credential is bound to: the pages whose fields may hold a saved login's secret."""
        return frozenset(
            entry.binding.origin for entry in self._credentials.values() if entry.binding.origin is not None
        )

    def get_password(self, label: str) -> str:
        """Get the password for a given label.

        Raises:
            KeyError: If the label is not found.
            ValueError: If the credential does not have a password.
        """
        if label not in self._credentials:
            raise KeyError(f"Credential label '{label}' not found in vault.")

        entry = self._credentials[label]
        if not entry.password:
            raise ValueError(f"Credential '{label}' does not have a password configured.")

        return entry.password

    def get_totp_token(self, label: str) -> str:
        """Generate a 6-digit TOTP token for a given label.

        Raises:
            KeyError: If the label is not found.
            ValueError: If the credential does not have a TOTP seed, or if the seed is invalid.
        """
        if label not in self._credentials:
            raise KeyError(f"Credential label '{label}' not found in vault.")

        entry = self._credentials[label]
        if not entry.totp_seed:
            raise ValueError(f"Credential '{label}' does not have a TOTP seed configured.")

        try:
            seed = entry.totp_seed.strip().replace(" ", "").upper()
            padding = (8 - len(seed) % 8) % 8
            seed += "=" * padding

            key = base64.b32decode(seed)
            msg = struct.pack(">Q", int(time.time() / 30))
            h = hmac.new(key, msg, hashlib.sha1).digest()
            o = h[19] & 15
            h_int = (struct.unpack(">I", h[o : o + 4])[0] & 0x7FFFFFFF) % 1000000
            return f"{h_int:06d}"
        except Exception as e:
            raise ValueError(f"Failed to generate TOTP token for '{label}': {e}") from e

    def list_labels(self) -> list[str]:
        """List all available credential labels."""
        return list(self._credentials.keys())


_global_credential_vault = CredentialVault()


def get_global_credential_vault() -> CredentialVault:
    """Get the global CredentialVault instance."""
    return _global_credential_vault
