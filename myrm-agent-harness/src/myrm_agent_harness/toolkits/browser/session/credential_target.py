"""Which form fields a vault credential may be typed into.

[INPUT]
- core.security.credential_fields::names_a_code (POS: the names that tell a one-time-code field)

[OUTPUT]
- FieldAttributes: the attributes of a field that decide whether a vault credential may be typed into it, and its page origin
- FIELD_ATTRIBUTES_JS: the script that reads FieldAttributes from a resolved element
- credential_target_refusal: why a credential must not be typed into a field, or None when it may be
- unbound_refusal / wrong_site_refusal / not_editable_refusal: why a credential is refused for a site it is not bound to
  or for a field that is disabled or read-only
- scripting_refusal: why the agent's JavaScript does not run on a page of a website a saved login is bound to
- WRITE_SECRET_AT_ORIGIN_JS: the script that checks the page's origin against the binding and writes the secret, in one
  call
- WriteOutcome: what that script reports: "filled", "wrong_origin" or "not_editable"

[POS]
Guards the fill_credential verb. A login password goes only into a password field, a TOTP code only into a one-time-code
field, a new-password field never receives a saved login, and a disabled or read-only field takes no value. Only the
attributes are read, so a refusal for any of these happens before the secret is fetched from the vault. The secret then
goes only into a field of the website the credential is bound to: the origin and the field's editability are checked
again in the page that holds the field, not from the top document, so a change since the read is refused at the write.
"""

from __future__ import annotations

from typing import Final, Literal, TypedDict

from myrm_agent_harness.core.security.credential_fields import names_a_code


class FieldAttributes(TypedDict):
    """The attributes that decide whether a vault credential may be typed into a field, and the field's page origin."""

    tag: str
    type: str
    autocomplete: str
    name: str
    id: str
    placeholder: str
    ariaLabel: str
    editable: bool
    origin: str


# The origin is the one of the document the element sits in, so a cross-site frame reports its own site.
# :read-write is false for a disabled control, one inside a disabled fieldset, and a read-only one.
FIELD_ATTRIBUTES_JS: Final = """(el) => ({
    tag: el.tagName.toLowerCase(),
    type: (el.getAttribute('type') || '').toLowerCase(),
    autocomplete: (el.getAttribute('autocomplete') || '').toLowerCase(),
    name: el.getAttribute('name') || '',
    id: el.id || '',
    placeholder: el.getAttribute('placeholder') || '',
    ariaLabel: el.getAttribute('aria-label') || '',
    editable: el.matches(':read-write'),
    origin: location.origin,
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
    if not field["editable"]:
        return not_editable_refusal(label)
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


def unbound_refusal(label: str) -> str:
    """Why the credential *label* is refused: no website is bound to it, so no page may take it."""
    return (
        f"Refused to fill credential {label!r}: it is not bound to a website, and only the user can bind it in the "
        "credentials settings"
    )


def wrong_site_refusal(label: str) -> str:
    """Why the credential *label* is refused on this page: the page is not the website it is bound to."""
    return f"Refused to fill credential {label!r}: this page is not the website it is bound to"


def not_editable_refusal(label: str) -> str:
    """Why the credential *label* is refused: the field is disabled or read-only, so it takes no value."""
    return f"Refused to fill credential {label!r}: the field is disabled or read-only"


def scripting_refusal() -> str:
    """Why the agent's JavaScript does not run here: the page belongs to a website a saved login is bound to."""
    return (
        "Refused to run JavaScript on this page: it belongs to a website a saved login is bound to, so its fields may "
        "hold the secret; read it with browser_snapshot_tool or act on it with browser_interact_tool"
    )


WriteOutcome = Literal["filled", "wrong_origin", "not_editable"]

# The origin check and the write are one synchronous call on the element's own document, so no navigation can land
# between them and the secret reaches only the website the credential is bound to. A frame of another origin is another
# document and fails the check; an opaque origin reads "null" and fails it too. A disabled or read-only field takes no
# value. The value goes through the native setter and then input and change fire, which is how a framework-controlled
# input (React, Vue) notices the change. A trusted keystroke is not used: Input.insertText types into whatever holds
# focus, and a frame can take focus between the check and the keystroke.
WRITE_SECRET_AT_ORIGIN_JS: Final = """(el, { origin, secret }) => {
  if (!(el instanceof HTMLInputElement) || location.origin !== origin) {
    return 'wrong_origin';
  }
  if (!el.matches(':read-write')) {
    return 'not_editable';
  }
  const setValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
  el.focus();
  setValue.call(el, secret);
  el.dispatchEvent(new Event('input', { bubbles: true, composed: true }));
  el.dispatchEvent(new Event('change', { bubbles: true }));
  return 'filled';
}"""
