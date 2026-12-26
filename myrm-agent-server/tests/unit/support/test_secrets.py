"""Unit tests for tests/support/test_secrets.py."""

from tests.support.test_secrets import (
    DEFAULT_E2E_MODEL,
    TestSecrets,
    apply_test_secrets_to_environ,
    clear_test_secrets_cache,
    effective_test_secrets,
    load_test_secrets,
    resolve_test_env,
)


def test_load_test_secrets_returns_mapping() -> None:
    secrets = load_test_secrets()
    assert isinstance(secrets, TestSecrets)
    assert isinstance(secrets.raw, dict)


def test_has_basic_credentials_false_when_empty() -> None:
    secrets = TestSecrets(raw={})
    assert secrets.has_basic_credentials is False


def test_model_defaults_to_the_code_side_default_when_nothing_names_one() -> None:
    secrets = TestSecrets(raw={"BASIC_API_KEY": "k", "BASIC_MODEL": "", "LITE_MODEL": None})

    assert secrets.basic_model == secrets.lite_model == DEFAULT_E2E_MODEL
    assert secrets.has_basic_credentials is True
    assert secrets.has_lite_credentials is True


def test_a_named_model_wins_and_lite_follows_basic_only_when_unnamed() -> None:
    assert TestSecrets(raw={"BASIC_MODEL": "vendor/basic"}).basic_model == "vendor/basic"
    assert TestSecrets(raw={"BASIC_MODEL": "vendor/basic"}).lite_model == "vendor/basic"
    assert TestSecrets(raw={"BASIC_MODEL": "vendor/basic", "LITE_MODEL": "vendor/lite"}).lite_model == "vendor/lite"


def test_resolve_test_env_prefers_environ_over_secrets(monkeypatch) -> None:
    monkeypatch.setenv("BASIC_MODEL", "from-env")
    assert resolve_test_env("BASIC_MODEL") == "from-env"


def test_resolve_test_env_falls_back_to_secrets(monkeypatch) -> None:
    monkeypatch.delenv("BASIC_MODEL", raising=False)
    file_value = load_test_secrets().get("BASIC_MODEL")
    if file_value:
        assert resolve_test_env("BASIC_MODEL") == file_value


def test_apply_test_secrets_to_environ(monkeypatch) -> None:
    monkeypatch.setenv("BASIC_API_KEY", "")
    apply_test_secrets_to_environ(TestSecrets(raw={"BASIC_API_KEY": "secret"}))
    assert resolve_test_env("BASIC_API_KEY") == "secret"
    clear_test_secrets_cache()


def test_apply_test_secrets_respects_existing_environ_by_default(monkeypatch) -> None:
    monkeypatch.setenv("BASIC_API_KEY", "from-shell")
    apply_test_secrets_to_environ(TestSecrets(raw={"BASIC_API_KEY": "from-file"}))
    assert resolve_test_env("BASIC_API_KEY") == "from-shell"
    clear_test_secrets_cache()


def test_effective_test_secrets_lets_a_set_environ_value_override_the_file(monkeypatch) -> None:
    monkeypatch.setattr(
        "tests.support.test_secrets.load_test_secrets",
        lambda: TestSecrets(raw={"BASIC_MODEL": "from-file", "LITE_MODEL": "lite-from-file", "BASIC_API_KEY": "key"}),
    )
    monkeypatch.setenv("BASIC_MODEL", " from-env ")
    monkeypatch.setenv("LITE_MODEL", "  ")
    monkeypatch.delenv("BASIC_API_KEY", raising=False)
    monkeypatch.setenv("UNDECLARED_KEY", "x")

    secrets = effective_test_secrets()

    assert secrets.basic_model == "from-env"
    assert secrets.lite_model == "lite-from-file"
    assert secrets.basic_api_key == "key"
    assert "UNDECLARED_KEY" not in secrets.raw


def test_effective_test_secrets_takes_the_model_endpoints_from_environ_when_the_file_declares_none(monkeypatch) -> None:
    """A file whose model groups are all commented out still lets a run name its own model; a blank value names nothing."""
    monkeypatch.setattr("tests.support.test_secrets.load_test_secrets", lambda: TestSecrets(raw={"SEARCH_SERVICE": "tavily"}))
    monkeypatch.setenv("BASIC_API_KEY", "basic-key")
    monkeypatch.setenv("BASIC_BASE_URL", "https://gateway.example/v1")
    monkeypatch.setenv("BASIC_MODEL", "vendor/basic-model")
    monkeypatch.setenv("LITE_API_KEY", "  ")
    monkeypatch.setenv("LITE_BASE_URL", "https://gateway.example/v1")
    monkeypatch.setenv("LITE_MODEL", "vendor/lite-model")

    secrets = effective_test_secrets()

    assert (secrets.basic_api_key, secrets.basic_base_url, secrets.basic_model) == (
        "basic-key",
        "https://gateway.example/v1",
        "vendor/basic-model",
    )
    assert (secrets.lite_base_url, secrets.lite_model) == ("https://gateway.example/v1", "vendor/lite-model")
    assert "LITE_API_KEY" not in secrets.raw
    assert secrets.get("SEARCH_SERVICE") == "tavily"
