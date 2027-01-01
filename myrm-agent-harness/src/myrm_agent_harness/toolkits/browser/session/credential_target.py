"""Which form fields a vault credential may be typed into.

[INPUT]
- core.security.credential_fields::names_a_code (POS: the names that tell a one-time-code field)

[OUTPUT]
- FieldAttributes: the attributes of a field that decide whether a vault credential may be typed into it
- FIELD_ATTRIBUTES_JS: the script that reads FieldAttributes from a resolved element
- credential_target_refusal: why a credential must not be typed into a field, or None when it may be

[POS]
Guards the fill_credential verb. A login password goes only into a password field, a TOTP code only into a one-time-code
field, and a new-password field never receives a saved login. Only the attributes are read, so a refusal happens before
the secret is fetched from the vault.
"""

from __future__ import annotations

from typing import Final, TypedDict

from myrm_agent_harness.core.security.credential_fields import names_a_code


class FieldAttributes(TypedDict):
    """The attributes of a form field that decide whether a vault credential may be typed into it."""

    tag: str
    type: str
    autocomplete: str
    name: str
    id: str
    placeholder: str
    ariaLabel: str


FIELD_ATTRIBUTES_JS: Final = """(el) => ({
    tag: el.tagName.toLowerCase(),
    type: (el.getAttribute('type') || '').toLowerCase(),
    autocomplete: (el.getAttribute('autocomplete') || '').toLowerCase(),
    name: el.getAttribute('name') || '',
    id: el.id || '',
    placeholder: el.getAttribute('placeholder') || '',
    ariaLabel: el.getAttribute('aria-label') || '',
})"""

_NEW_PASSWORD: Final = "new-password"
_CURRENT_PASSWORD: Final = "current-password"
_ONE_TIME_CODE: Final = "one-time-code"
# A code is typed into a text-like input only: a password-type field is a login password's place, never a code's.
_CODE_INPUT_TYPES: Final = frozenset({"", "text", "tel", "number"})


def credential_target_refusal(field: FieldAttributes, label: str, *, totp: bool) -> str | None:
    """Why the credential *label* must not be typed into *field*; None when it may be."""
    if field["tag"] != "input":
        return f"Refused to fill credential {label!r}: the target is not an input field"
    tokens = set(field["autocomplete"].split())
    if _NEW_PASSWORD in tokens:
        return (
            f"Refused to fill credential {label!r}: the target is a new-password field, which never takes a saved login"
        )
    if totp:
        if _ONE_TIME_CODE in tokens or (
            field["type"] in _CODE_INPUT_TYPES
            and names_a_code(field["name"], field["id"], field["placeholder"], field["ariaLabel"])
        ):
            return None
        return f"Refused to fill credential {label!r}: the target is not a one-time-code field"
    if _ONE_TIME_CODE in tokens:
        return f"Refused to fill credential {label!r}: the target is a one-time-code field"
    if field["type"] == "password" or _CURRENT_PASSWORD in tokens:
        return None
    return f"Refused to fill credential {label!r}: the target is not a password field"
