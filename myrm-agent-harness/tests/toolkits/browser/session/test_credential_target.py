"""Which form fields a vault credential may be typed into, judged by the attributes of the field alone."""

from __future__ import annotations

from typing import cast

import pytest

from myrm_agent_harness.toolkits.browser.session.credential_target import (
    FieldAttributes,
    credential_target_refusal,
    not_editable_refusal,
)

_BLANK: FieldAttributes = {
    "tag": "input",
    "type": "",
    "autocomplete": "",
    "name": "",
    "id": "",
    "placeholder": "",
    "ariaLabel": "",
    "editable": True,
    "origin": "https://page.example",
}
_PASSWORD_LABEL = "github-password"
_TOTP_LABEL = "github-totp"


def _field(**attributes: str | bool) -> FieldAttributes:
    return cast(FieldAttributes, {**_BLANK, **attributes})


@pytest.mark.parametrize(
    "field",
    [
        _field(type="password"),
        _field(type="password", autocomplete="off"),
        _field(type="text", autocomplete="current-password"),
    ],
)
def test_a_login_password_may_go_into_a_password_field(field: FieldAttributes) -> None:
    assert credential_target_refusal(field, _PASSWORD_LABEL, totp=False) is None


@pytest.mark.parametrize(
    ("field", "reason"),
    [
        (_field(type="password", autocomplete="new-password"), "the target is a new-password field"),
        (_field(type="text", autocomplete="new-password"), "the target is a new-password field"),
        (_field(type="password", autocomplete="one-time-code"), "the target is a one-time-code field"),
        (_field(type="text"), "the target is not a password field"),
        (_field(type="text", name="password"), "the target is not a password field"),
        (_field(tag="textarea", type="password"), "the target is not an input field"),
    ],
)
def test_a_login_password_is_refused_outside_a_password_field(field: FieldAttributes, reason: str) -> None:
    refusal = credential_target_refusal(field, _PASSWORD_LABEL, totp=False)

    assert refusal is not None
    assert refusal.startswith(f"Refused to fill credential {_PASSWORD_LABEL!r}: {reason}")


@pytest.mark.parametrize(
    "field",
    [
        _field(autocomplete="one-time-code"),
        _field(type="password", autocomplete="one-time-code"),
        _field(type="tel", name="otp"),
        _field(type="text", name="verification_code"),
        _field(type="text", id="totp-input"),
        _field(type="number", placeholder="Enter 6-digit verification code"),
        _field(type="text", name="otpCode"),
        _field(type="text", id="twoFA"),
        _field(type="text", name="oneTimePassword"),
    ],
)
def test_a_totp_code_may_go_into_a_one_time_code_field(field: FieldAttributes) -> None:
    assert credential_target_refusal(field, _TOTP_LABEL, totp=True) is None


@pytest.mark.parametrize(
    ("field", "reason"),
    [
        (_field(type="password", name="otp"), "the target is not a one-time-code field"),
        (_field(type="email", name="otp"), "the target is not a one-time-code field"),
        (_field(type="text", name="email"), "the target is not a one-time-code field"),
        (_field(type="text", name="footprint"), "the target is not a one-time-code field"),
        (_field(type="text", name="verify-address"), "the target is not a one-time-code field"),
        (_field(type="text", placeholder="one time purchase"), "the target is not a one-time-code field"),
        (_field(type="text"), "the target is not a one-time-code field"),
        (_field(type="password", autocomplete="new-password"), "the target is a new-password field"),
        (_field(type="text", autocomplete="new-password one-time-code"), "the target is a new-password field"),
        (_field(tag="select", autocomplete="one-time-code"), "the target is not an input field"),
    ],
)
def test_a_totp_code_is_refused_outside_a_one_time_code_field(field: FieldAttributes, reason: str) -> None:
    refusal = credential_target_refusal(field, _TOTP_LABEL, totp=True)

    assert refusal is not None
    assert refusal.startswith(f"Refused to fill credential {_TOTP_LABEL!r}: {reason}")


def test_a_one_time_code_field_refuses_a_login_password() -> None:
    field = _field(autocomplete="one-time-code")

    refusal = credential_target_refusal(field, _PASSWORD_LABEL, totp=False)

    assert refusal is not None
    assert refusal.startswith(f"Refused to fill credential {_PASSWORD_LABEL!r}: the target is a one-time-code field")


@pytest.mark.parametrize("totp", [False, True])
@pytest.mark.parametrize(
    "field",
    [
        _field(type="password", autocomplete="current-password", editable=False),
        _field(type="text", name="otp", editable=False),
    ],
)
def test_a_field_that_takes_no_value_is_refused_before_its_type_is_judged(field: FieldAttributes, totp: bool) -> None:
    label = _TOTP_LABEL if totp else _PASSWORD_LABEL

    assert credential_target_refusal(field, label, totp=totp) == not_editable_refusal(label)
