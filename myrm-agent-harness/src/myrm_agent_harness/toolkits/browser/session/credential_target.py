"""Which form fields a vault credential may be typed into.

[INPUT]
- (none)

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

import re
from typing import Final, TypedDict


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
# A code field that does not declare autocomplete="one-time-code" names itself by a whole word of its name, id,
# placeholder or aria-label. Words, not substrings: "footprint" contains "otp" and names no code.
_CODE_WORDS: Final = frozenset({"otp", "totp", "mfa", "2fa", "passcode", "authenticator"})
# Compound names of a code, matched inside the joined words. A word alone ("verify", "one time") names an address or
# a purchase as readily as a code, so only the compound form counts.
_CODE_PHRASES: Final = (
    "onetimecode",
    "onetimepassword",
    "onetimepasscode",
    "onetimepin",
    "verificationcode",
    "verifycode",
    "twofa",
)
_CAMEL_BOUNDARY: Final = re.compile(r"(?<=[a-z])(?=[A-Z])")
_WORD: Final = re.compile(r"[a-z0-9]+")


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
        if _ONE_TIME_CODE in tokens or (field["type"] in _CODE_INPUT_TYPES and _names_a_code(field)):
            return None
        return f"Refused to fill credential {label!r}: the target is not a one-time-code field"
    if _ONE_TIME_CODE in tokens:
        return f"Refused to fill credential {label!r}: the target is a one-time-code field"
    if field["type"] == "password" or _CURRENT_PASSWORD in tokens:
        return None
    return f"Refused to fill credential {label!r}: the target is not a password field"


def _names_a_code(field: FieldAttributes) -> bool:
    for key in ("name", "id", "placeholder", "ariaLabel"):
        words = _WORD.findall(_CAMEL_BOUNDARY.sub(" ", field[key]).lower())
        if _CODE_WORDS.intersection(words) or any(phrase in "".join(words) for phrase in _CODE_PHRASES):
            return True
    return False
