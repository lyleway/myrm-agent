"""A sentence of the app as a user reads it: a locale file's template with its plural slots filled.

[INPUT]
- (standard library only)

[OUTPUT]
- worded: a template as the app's formatter writes it for the given counts

[POS]
Shared by the Chrome E2E checks that hold what a page says against the wording the locale files ship. Only the slots the
locale files use are read: ``{name, plural, one {...} other {...}}`` with ``#`` for the count, where a language that has
no ``one`` form (Chinese) uses ``other`` for every count.
"""

from __future__ import annotations

import re

_PLURAL = re.compile(r"\{(\w+), plural, ((?:\w+ \{[^{}]*\} ?)+)\}")
_FORM = re.compile(r"(\w+) \{([^{}]*)\}")


def worded(template: str, **counts: int) -> str:
    """``template`` with each plural slot filled for the count of its name in ``counts``."""

    def fill(slot: re.Match[str]) -> str:
        count = counts[slot.group(1)]
        forms: dict[str, str] = dict(_FORM.findall(slot.group(2)))
        return forms["one" if count == 1 and "one" in forms else "other"].replace("#", str(count))

    return _PLURAL.sub(fill, template)
