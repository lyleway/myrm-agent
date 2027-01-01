"""Browser toolkit shared selectors.

[INPUT]
None

[OUTPUT]
- PASSWORD_FIELD_SELECTOR: CSS selector for the secret fields of a login (passwords and one-time codes).

[POS]
Shared constants and selectors for the browser toolkit.
"""

# A highly robust CSS selector for the secret fields of a login: passwords and one-time codes. It masks them wherever they
# are shown; which fields a vault credential may be typed into is decided separately (session/credential_target.py).
# Covers native type="password", as well as common name/id/placeholder/aria-label patterns
# used in "show password" toggles or custom components.
PASSWORD_FIELD_SELECTOR = (
    'input[type="password"], '
    'input[autocomplete*="password" i], '
    'input[autocomplete~="one-time-code" i], '
    'input[name*="password" i], input[name*="passwd" i], input[name*="pwd" i], input[name*="passcode" i], '
    'input[id*="password" i], input[id*="passwd" i], input[id*="pwd" i], input[id*="passcode" i], '
    'input[placeholder*="password" i], input[placeholder*="passwd" i], input[placeholder*="pwd" i], input[placeholder*="passcode" i], '
    'input[aria-label*="password" i], input[aria-label*="passwd" i], input[aria-label*="pwd" i], input[aria-label*="passcode" i], '
    'textarea[name*="password" i], textarea[name*="passwd" i], textarea[name*="pwd" i], textarea[name*="passcode" i], '
    'textarea[id*="password" i], textarea[id*="passwd" i], textarea[id*="pwd" i], textarea[id*="passcode" i]'
)
