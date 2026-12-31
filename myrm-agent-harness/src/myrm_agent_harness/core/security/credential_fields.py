"""The words a form field names itself with, which tell a one-time-code field from the rest.

[INPUT]
- (none)

[OUTPUT]
- names_a_code: whether one of the names a field carries names a one-time code

[POS]
Shared by the browser and the desktop guards of the fill_credential verb. Each reads the names its platform exposes (an
input's name, id, placeholder and aria-label; an element's accessible name) and asks this one question of them.
"""

from __future__ import annotations

import re
from typing import Final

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


def names_a_code(*names: str) -> bool:
    """Whether one of *names* names a one-time code, by a code word as a whole word or by a code compound."""
    for name in names:
        words = _WORD.findall(_CAMEL_BOUNDARY.sub(" ", name).lower())
        if _CODE_WORDS.intersection(words) or any(phrase in "".join(words) for phrase in _CODE_PHRASES):
            return True
    return False
