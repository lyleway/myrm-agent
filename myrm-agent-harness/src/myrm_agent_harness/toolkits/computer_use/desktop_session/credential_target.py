"""Which desktop elements a vault credential may be typed into.

[INPUT]
- core.security.credential_fields::names_a_code (POS: the names that tell a one-time-code field)
- dref.types::is_secure_role (POS: the roles of a secure input, which a desktop element reports)

[OUTPUT]
- desktop_credential_refusal: why a credential must not be typed into an element, or None when it may be

[POS]
Guards the fill_credential verb of the desktop session, as the browser's credential_target guards its own. A desktop
element carries no autocomplete or type attribute, so a password goes only into a secure input, and a TOTP code only
into an element that is not secure and whose accessible name names a code. The refusal comes before the vault is read.
"""

from __future__ import annotations

from myrm_agent_harness.core.security.credential_fields import names_a_code
from myrm_agent_harness.toolkits.computer_use.dref.types import is_secure_role


def desktop_credential_refusal(*, role: str, name: str, label: str, totp: bool) -> str | None:
    """Why the credential *label* must not be typed into an element of *role* named *name*; None when it may be."""
    secure = is_secure_role(role)
    if totp:
        if secure or not names_a_code(name):
            return f"Refused to fill credential {label!r}: the target is not a one-time-code field"
        return None
    if secure:
        return None
    return f"Refused to fill credential {label!r}: the target is not a password field"
