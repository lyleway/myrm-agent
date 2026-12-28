"""Unit tests for shared E2E provider-seed helpers."""

from __future__ import annotations

import pytest

from tests.support.e2e_provider_seed import (
    ResolvedE2ELlmEndpoints,
    _chat_probe_max_tokens,
    _chat_probe_model,
    resolve_e2e_llm_endpoints,
)
from tests.support.test_secrets import DEFAULT_E2E_MODEL, TestSecrets, effective_test_secrets


def test_resolve_e2e_llm_endpoints_keeps_configured_urls_when_probe_ok(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secrets = TestSecrets(
        raw={
            "BASIC_API_KEY": "k-basic",
            "BASIC_BASE_URL": "http://localhost:20128/v1",
            "BASIC_MODEL": "openai-like/auto/best-coding",
            "LITE_API_KEY": "k-lite",
            "LITE_BASE_URL": "http://localhost:20128/v1",
            "LITE_MODEL": "openai-like/opencode-go/deepseek-v4-flash",
        }
    )
    monkeypatch.setattr(
        "tests.support.e2e_provider_seed.probe_openai_compatible_base",
        lambda _url, timeout_sec=3.0: True,
    )
    monkeypatch.setattr(
        "tests.support.e2e_provider_seed.probe_llm_api_key",
        lambda *_args, **_kwargs: True,
    )

    resolved = resolve_e2e_llm_endpoints(secrets)

    assert resolved == ResolvedE2ELlmEndpoints(
        basic_base_url="http://localhost:20128/v1",
        basic_model="openai-like/auto/best-coding",
        basic_api_key="k-basic",
        lite_base_url="http://localhost:20128/v1",
        lite_model="openai-like/opencode-go/deepseek-v4-flash",
        lite_api_key="k-lite",
    )


def test_resolve_e2e_llm_endpoints_follows_a_model_set_in_the_process_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "tests.support.test_secrets.load_test_secrets",
        lambda: TestSecrets(
            raw={
                "BASIC_API_KEY": "k-basic",
                "BASIC_BASE_URL": "http://localhost:20128/v1",
                "BASIC_MODEL": "openai-like/retired-model",
            }
        ),
    )
    monkeypatch.setenv("BASIC_MODEL", "openai-like/live-model")
    # conftest copies the real .env.test into the environment, so the settings this test does not name are cleared, whatever model group is on.
    for key in ("BASIC_API_KEY", "BASIC_BASE_URL", "LITE_API_KEY", "LITE_BASE_URL", "LITE_MODEL"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(
        "tests.support.e2e_provider_seed.probe_openai_compatible_base",
        lambda _url, timeout_sec=3.0: True,
    )
    probed: list[str] = []

    def probe(_url: str, _key: str, model: str) -> bool:
        probed.append(model)
        return True

    monkeypatch.setattr("tests.support.e2e_provider_seed.probe_llm_api_key", probe)

    resolved = resolve_e2e_llm_endpoints()

    assert resolved.basic_model == resolved.lite_model == "openai-like/live-model"
    assert probed == ["openai-like/live-model"]


def test_resolve_e2e_llm_endpoints_names_the_connection_settings_nothing_provides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("tests.support.test_secrets.load_test_secrets", lambda: TestSecrets(raw={"SEARCH_SERVICE": "tavily"}))
    for key in ("BASIC_API_KEY", "BASIC_BASE_URL"):
        monkeypatch.delenv(key, raising=False)

    with pytest.raises(RuntimeError, match="needs BASIC_API_KEY, BASIC_BASE_URL from .env.test"):
        resolve_e2e_llm_endpoints()


def test_resolve_e2e_llm_endpoints_uses_the_default_model_when_nothing_names_one(monkeypatch: pytest.MonkeyPatch) -> None:
    probed: list[str] = []

    def probe(_url: str, _key: str, model: str) -> bool:
        probed.append(model)
        return True

    monkeypatch.setattr("tests.support.e2e_provider_seed.probe_llm_api_key", probe)

    resolved = resolve_e2e_llm_endpoints(
        TestSecrets(raw={"BASIC_API_KEY": "k-basic", "BASIC_BASE_URL": "https://gateway.example/v1"})
    )

    assert resolved.basic_model == resolved.lite_model == DEFAULT_E2E_MODEL
    assert probed == [DEFAULT_E2E_MODEL]


@pytest.mark.e2e
def test_default_model_passes_the_live_chat_preflight() -> None:
    """The default is a model the real provider answers: the file's connection settings with no model named."""
    secrets = effective_test_secrets()
    connection_only = TestSecrets(raw={"BASIC_API_KEY": secrets.basic_api_key, "BASIC_BASE_URL": secrets.basic_base_url})

    assert resolve_e2e_llm_endpoints(connection_only).basic_model == DEFAULT_E2E_MODEL


def test_resolve_e2e_llm_endpoints_raises_when_local_gateway_down(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secrets = TestSecrets(
        raw={
            "BASIC_API_KEY": "k-basic",
            "BASIC_BASE_URL": "http://localhost:20128/v1",
            "BASIC_MODEL": "openai-like/auto/best-coding",
        }
    )
    monkeypatch.setattr(
        "tests.support.e2e_provider_seed.probe_openai_compatible_base",
        lambda _url, timeout_sec=3.0: False,
    )

    with pytest.raises(RuntimeError, match="unreachable"):
        resolve_e2e_llm_endpoints(secrets)


def test_resolve_e2e_llm_endpoints_raises_when_gateway_key_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secrets = TestSecrets(
        raw={
            "BASIC_API_KEY": "k-basic",
            "BASIC_BASE_URL": "http://localhost:20128/v1",
            "BASIC_MODEL": "openai-like/agnes-2.5-flash",
        }
    )
    monkeypatch.setattr(
        "tests.support.e2e_provider_seed.probe_openai_compatible_base",
        lambda _url, timeout_sec=3.0: True,
    )
    monkeypatch.setattr(
        "tests.support.e2e_provider_seed.probe_llm_api_key",
        lambda *_args, **_kwargs: False,
    )

    with pytest.raises(RuntimeError, match="rejected BASIC_API_KEY"):
        resolve_e2e_llm_endpoints(secrets)


def test_resolve_e2e_llm_endpoints_raises_when_direct_endpoint_model_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secrets = TestSecrets(
        raw={
            "BASIC_API_KEY": "k-basic",
            "BASIC_BASE_URL": "https://opencode.ai/zen/go/v1",
            "BASIC_MODEL": "openai-like/ox-alpha-free",
        }
    )
    monkeypatch.setattr(
        "tests.support.e2e_provider_seed.probe_llm_api_key",
        lambda *_args, **_kwargs: False,
    )

    with pytest.raises(RuntimeError, match="BASIC_MODEL chat preflight failed"):
        resolve_e2e_llm_endpoints(secrets)


def test_chat_probe_model_preserves_combo_pattern_for_local_gateway() -> None:
    assert (
        _chat_probe_model(
            "http://localhost:20128/v1",
            "openai-like/agnes-2.5-flash",
        )
        == "openai-like/agnes-2.5-flash"
    )
    assert (
        _chat_probe_model(
            "https://apihub.agnes-ai.com/v1",
            "openai-like/agnes-2.5-flash",
        )
        == "agnes-2.5-flash"
    )
    assert _chat_probe_max_tokens("http://localhost:20128/v1") == 16
    assert _chat_probe_max_tokens("https://api.minimaxi.com/v1") == 1


def test_opencode_go_preset_prefix_seeds_preset_provider_and_probes_bare_model() -> None:
    from tests.support.e2e_provider_seed import infer_provider_id, strip_provider_prefix

    raw = "opencode_go/muse-spark-1.3-contributor"
    assert infer_provider_id(raw) == "opencode_go"
    assert strip_provider_prefix(raw) == "muse-spark-1.3-contributor"
    assert _chat_probe_model("https://opencode.ai/zen/go/v1", raw) == "muse-spark-1.3-contributor"


def test_probe_llm_api_key_once_injects_opencode_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import urllib.request

    from tests.support.e2e_provider_seed import _probe_llm_api_key_once

    captured_headers: dict[str, str] = {}

    class DummyResponse:
        status = 200

        def __enter__(self) -> DummyResponse:
            return self

        def __exit__(self, *args: object) -> None:
            pass

    def dummy_urlopen(req: urllib.request.Request, **_kwargs: object) -> DummyResponse:
        nonlocal captured_headers
        captured_headers = dict(req.headers)
        return DummyResponse()

    monkeypatch.setattr(urllib.request, "urlopen", dummy_urlopen)

    ok = _probe_llm_api_key_once(
        base_url="https://opencode.ai/zen/go/v1",
        api_key="sk-test",
        model="openai-like/deepseek-v4-flash",
    )
    assert ok is True
    # Header keys in Request.headers may be case-folded or title-cased
    headers_lower = {k.lower(): v for k, v in captured_headers.items()}
    assert headers_lower.get("x-opencode-session") == "e2e-preflight-session"
    assert headers_lower.get("user-agent") == "Myrm-E2E/1.0"


def _upstream_that_answers_after(latency_sec: float, monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Make the chat probe talk to an upstream whose answer takes ``latency_sec``; the waits the probe allowed, per attempt."""
    import time
    import urllib.request

    allowed: list[float] = []

    class Answer:
        status = 200

        def __enter__(self) -> Answer:
            return self

        def __exit__(self, *args: object) -> None:
            pass

    def urlopen(_request: urllib.request.Request, *, timeout: float) -> Answer:
        allowed.append(timeout)
        if timeout < latency_sec:
            raise TimeoutError("the upstream has not answered yet")
        return Answer()

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)
    return allowed


def test_probe_llm_api_key_waits_for_a_slow_upstream_that_does_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    """A free upstream took 18 seconds for a one-word prompt on a loaded host: that is a working model, not a refusal."""
    from tests.support.e2e_provider_seed import probe_llm_api_key

    allowed = _upstream_that_answers_after(18.2, monkeypatch)

    assert probe_llm_api_key("https://llm.example.test/v1", "sk-test", "openai-like/example-model") is True
    assert allowed == [30.0]


def test_probe_llm_api_key_gives_up_on_an_upstream_that_never_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.support.e2e_provider_seed import probe_llm_api_key

    allowed = _upstream_that_answers_after(float("inf"), monkeypatch)

    assert probe_llm_api_key("https://llm.example.test/v1", "sk-test", "openai-like/example-model") is False
    assert allowed == [30.0, 30.0, 30.0]


def test_seeding_the_providers_names_the_models_the_run_uses(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A tool-call batch is made by some models and not by others, so a LIVE run's log has to say which model answered it."""
    import cdp_chat.support as chat_support

    from tests.support import e2e_provider_seed as seed

    endpoints = ResolvedE2ELlmEndpoints(
        "http://basic.test/v1", "opencode_go/basic-model", "k-basic", "http://lite.test/v1", "opencode_go/lite-model", "k-lite"
    )
    written: list[dict[str, object]] = []
    monkeypatch.setattr(seed, "resolve_e2e_llm_endpoints", lambda: endpoints)
    monkeypatch.setattr(seed, "remember_provider_config_for_restore", lambda current, *, api_url: None)
    monkeypatch.setattr(chat_support, "fetch_config_value", lambda config_key, *, api_url=None: {})
    monkeypatch.setattr(chat_support, "put_config_value", lambda config_key, value, *, api_url=None: written.append(value))

    assert seed.seed_live_e2e_providers("http://api.test") is endpoints

    assert "E2E_LIVE_MODELS: basic=opencode_go/basic-model lite=opencode_go/lite-model" in capsys.readouterr().out
    assert len(written) == 1


def test_offline_default_model_selects_a_no_auth_provider_and_keeps_the_rest_of_the_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A chat test that never sends still needs a resolvable default model, with no credential and no live endpoint."""
    import cdp_chat.support as chat_support

    from tests.support import e2e_provider_seed as seed

    current: dict[str, object] = {"providers": [], "defaultModelConfig": {"kept": 1}, "customModelInfo": {}}
    written: list[dict[str, object]] = []
    remembered: list[dict[str, object]] = []
    monkeypatch.setattr(chat_support, "fetch_config_value", lambda config_key, *, api_url=None: current)
    monkeypatch.setattr(chat_support, "put_config_value", lambda config_key, value, *, api_url=None: written.append(value))
    monkeypatch.setattr(seed, "remember_provider_config_for_restore", lambda snapshot, *, api_url: remembered.append(snapshot))

    seed.seed_offline_default_model("http://api.test")

    assert remembered == [current]
    [value] = written
    dmc = value["defaultModelConfig"]
    assert isinstance(dmc, dict)
    assert dmc["baseModel"]["primary"] == {"providerId": "ollama", "model": "e2e-offline"}
    assert dmc["kept"] == 1
    assert value["providers"] == []
