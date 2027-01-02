import pytest

from myrm_agent_harness.core.security.credential_binding import CredentialBinding
from myrm_agent_harness.core.security.credential_vault import CredentialVault, get_global_credential_vault

_SITE = CredentialBinding.of(origin="https://example.com", desktop_app_id=None)


def test_credential_vault_add_remove():
    vault = CredentialVault()
    vault.add_credential("test-label", binding=_SITE, password="password123")
    assert vault.get_password("test-label") == "password123"

    vault.remove_credential("test-label")
    with pytest.raises(KeyError):
        vault.get_password("test-label")


def test_credential_vault_clear():
    vault = CredentialVault()
    vault.add_credential("test1", binding=_SITE, password="p1")
    vault.add_credential("test2", binding=_SITE, password="p2")

    vault.clear()
    assert len(vault.list_labels()) == 0


def test_credential_vault_no_password():
    vault = CredentialVault()
    vault.add_credential("test-label", binding=_SITE, totp_seed="JBSWY3DPEHPK3PXP")
    with pytest.raises(ValueError, match="does not have a password"):
        vault.get_password("test-label")


def test_credential_vault_totp():
    vault = CredentialVault()
    vault.add_credential("test-totp", binding=_SITE, totp_seed="JBSWY3DPEHPK3PXP")

    token = vault.get_totp_token("test-totp")
    assert len(token) == 6
    assert token.isdigit()


def test_credential_vault_totp_invalid_seed():
    vault = CredentialVault()
    vault.add_credential("test-totp", binding=_SITE, totp_seed="INVALID_SEED_!@#")
    with pytest.raises(ValueError, match="Failed to generate TOTP"):
        vault.get_totp_token("test-totp")


def test_credential_vault_no_totp():
    vault = CredentialVault()
    vault.add_credential("test-label", binding=_SITE, password="password123")
    with pytest.raises(ValueError, match="does not have a TOTP seed"):
        vault.get_totp_token("test-label")


def test_binding_of_returns_the_binding_the_credential_was_added_with():
    vault = CredentialVault()
    vault.add_credential("github", binding=_SITE, password="pw")
    assert vault.binding_of("github") == _SITE


def test_binding_of_an_unbound_credential_returns_an_empty_binding():
    vault = CredentialVault()
    vault.add_credential("loose", binding=CredentialBinding(), password="pw")
    assert vault.binding_of("loose") == CredentialBinding()


def test_binding_of_a_label_not_in_the_vault_is_none():
    assert CredentialVault().binding_of("missing") is None


def test_bound_origins_lists_each_bound_website_once_and_skips_unbound_credentials():
    vault = CredentialVault()
    vault.add_credential("first", binding=_SITE, password="p1")
    vault.add_credential("second", binding=_SITE, totp_seed="JBSWY3DPEHPK3PXP")
    vault.add_credential("bank", binding=CredentialBinding.of(origin="https://bank.example", desktop_app_id=None))
    vault.add_credential("loose", binding=CredentialBinding(), password="pw")

    assert vault.bound_origins() == frozenset({"https://example.com", "https://bank.example"})

    vault.clear()
    assert vault.bound_origins() == frozenset()


def test_global_vault():
    vault = get_global_credential_vault()
    assert isinstance(vault, CredentialVault)
