"""Which desktop elements a vault credential may be typed into: a password only into a secure input, and a TOTP code only
into an element named as a code."""

from __future__ import annotations

import pytest

from myrm_agent_harness.core.security.credential_fields import names_a_code
from myrm_agent_harness.toolkits.computer_use.desktop_session.credential_target import desktop_credential_refusal


@pytest.mark.parametrize("role", ["AXSecureTextField", "PasswordBox", "password", "secure_text_field"])
def test_a_password_goes_into_a_secure_input(role: str) -> None:
    assert desktop_credential_refusal(role=role, name="", label="login", totp=False) is None


@pytest.mark.parametrize("role", ["textField", "AXTextField", "textbox", "searchbox"])
def test_a_password_is_refused_in_a_plain_input(role: str) -> None:
    assert desktop_credential_refusal(role=role, name="Username", label="login", totp=False) == (
        "Refused to fill credential 'login': the target is not a password field"
    )


@pytest.mark.parametrize("name", ["Verification code", "One-time code", "2FA token", "TOTP", "authenticatorCode"])
def test_a_totp_goes_into_an_element_named_as_a_code(name: str) -> None:
    assert desktop_credential_refusal(role="textField", name=name, label="login-totp", totp=True) is None


@pytest.mark.parametrize("name", ["Username", "Footprint", "Verify email", "", "Password"])
def test_a_totp_is_refused_in_an_element_not_named_as_a_code(name: str) -> None:
    assert desktop_credential_refusal(role="textField", name=name, label="login-totp", totp=True) == (
        "Refused to fill credential 'login-totp': the target is not a one-time-code field"
    )


def test_a_totp_is_refused_in_a_secure_input_even_when_named_as_a_code() -> None:
    assert desktop_credential_refusal(role="PasswordBox", name="Verification code", label="login-totp", totp=True) == (
        "Refused to fill credential 'login-totp': the target is not a one-time-code field"
    )


@pytest.mark.parametrize(
    ("name", "expected"),
    [("OTP code", True), ("2fa", True), ("footprint", False), ("Verify", False), ("Verify email", False)],
)
def test_names_a_code_by_whole_words_and_compounds(name: str, expected: bool) -> None:
    assert names_a_code(name) is expected
