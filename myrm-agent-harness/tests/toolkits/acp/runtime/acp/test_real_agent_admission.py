"""An agent the host drives over ACP is not admitted until the real binary has been run against what it needs.

Every ACP agent in the registry is held to the same suites: a scripted model to answer its turns (permission round
trips, session continuity), and the record of what its ``initialize`` answered when the runtime was built on it. An
agent added to the registry without them fails here, so the ones that make the runtime work are never taken on trust.

What an agent is exempt from, its contract says: one that cannot be shown to ask is run as ``allow_all`` and left out
of the round trips of a host's answer, and the binary every real turn starts is its adapter's when it has one. No
registered agent has that shape yet, so ``ADAPTER_ENGINE`` shows it.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Sequence
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.acp.drivers import DriverSpec, all_drivers
from tests.toolkits.acp._fake_model_apis import FakeOpenAiChatApi
from tests.toolkits.acp.acp_contract import ACP_ARGS, ADVERTISED_SESSION_CAPABILITIES
from tests.toolkits.acp.cli_contract import agent_binary

from ._real_agents import SCRIPTED_AGENTS, ScriptedAgent, asking_agents, default_mode, scripted_pool

# How the test agent of ``ADAPTER_ENGINE`` is pointed at its scripted model: by a file in its home alone.
_ADAPTER_SCRIPT = ScriptedAgent(
    api=FakeOpenAiChatApi,
    env=lambda url: {},
    files=lambda url: {"models.json": json.dumps({"baseUrl": f"{url}/v1"})},
)


def _acp_agents(specs: Sequence[DriverSpec]) -> set[str]:
    return {spec.backend for spec in specs if spec.transport == "acp"}


def _unscripted(specs: Sequence[DriverSpec], scripted: Collection[str]) -> list[str]:
    """The ACP agents without a scripted model, and the scripted models of no ACP agent."""
    acp = _acp_agents(specs)
    return [
        *(f"{name} has no scripted model" for name in sorted(acp - set(scripted))),
        *(f"{name} has a scripted model and is no ACP agent of the registry" for name in sorted(set(scripted) - acp)),
    ]


def _unrecorded(specs: Sequence[DriverSpec], launch: Collection[str], recorded: Collection[str]) -> list[str]:
    """The ACP agents whose launch arguments or ``initialize`` answer are not on record."""
    acp = _acp_agents(specs)
    return [
        *(f"{name} has no launch arguments on record" for name in sorted(acp - set(launch))),
        *(f"{name} has no initialize answer on record" for name in sorted(acp - set(recorded))),
    ]


def _on_path(monkeypatch: pytest.MonkeyPatch, *names: str) -> None:
    """A PATH that holds exactly ``names``, each as ``/opt/bin/<name>``."""
    monkeypatch.setattr("shutil.which", lambda name: f"/opt/bin/{name}" if name in names else None)


def test_every_agent_driven_over_acp_has_a_scripted_model_the_real_binary_runs_against() -> None:
    assert _unscripted(all_drivers(), SCRIPTED_AGENTS) == []


def test_every_agent_driven_over_acp_has_its_initialize_answer_on_record() -> None:
    assert _unrecorded(all_drivers(), ACP_ARGS, ADVERTISED_SESSION_CAPABILITIES) == []


@pytest.mark.usefixtures("adapter_engine")
def test_an_agent_added_to_the_registry_alone_is_not_admitted() -> None:
    assert _unscripted(all_drivers(), SCRIPTED_AGENTS) == ["relay has no scripted model"]
    assert _unrecorded(all_drivers(), ACP_ARGS, ADVERTISED_SESSION_CAPABILITIES) == [
        "relay has no launch arguments on record",
        "relay has no initialize answer on record",
    ]


@pytest.mark.usefixtures("adapter_engine")
def test_an_agent_with_its_scripted_model_and_its_records_is_admitted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(SCRIPTED_AGENTS, "relay", _ADAPTER_SCRIPT)
    monkeypatch.setitem(ACP_ARGS, "relay", ())
    monkeypatch.setitem(ADVERTISED_SESSION_CAPABILITIES, "relay", frozenset({"list"}))

    assert _unscripted(all_drivers(), SCRIPTED_AGENTS) == []
    assert _unrecorded(all_drivers(), ACP_ARGS, ADVERTISED_SESSION_CAPABILITIES) == []


def test_a_scripted_model_of_an_agent_the_registry_does_not_know_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(SCRIPTED_AGENTS, "relay", _ADAPTER_SCRIPT)

    assert _unscripted(all_drivers(), SCRIPTED_AGENTS) == [
        "relay has a scripted model and is no ACP agent of the registry"
    ]


def test_the_registered_agents_that_show_they_ask_are_run_as_safe_and_pi_as_allow_all() -> None:
    assert {name: default_mode(name) for name in SCRIPTED_AGENTS} == {
        **dict.fromkeys(SCRIPTED_AGENTS, "safe"),
        "pi": "allow_all",
    }
    assert asking_agents() == ["gemini", "kimi", "opencode", "qwen"]


@pytest.mark.usefixtures("adapter_engine")
def test_an_agent_without_ask_proof_is_run_as_allow_all_and_is_no_asking_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    asking = asking_agents()
    monkeypatch.setitem(SCRIPTED_AGENTS, "relay", _ADAPTER_SCRIPT)

    assert default_mode("relay") == "allow_all"
    assert asking_agents() == asking


@pytest.mark.usefixtures("adapter_engine")
def test_a_pool_registers_an_agent_without_ask_proof_as_allow_all_through_its_adapter(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setitem(SCRIPTED_AGENTS, "relay", _ADAPTER_SCRIPT)
    _on_path(monkeypatch, "relay", "relay-acp")

    pool = scripted_pool("relay", FakeOpenAiChatApi(), tmp_path)

    config = pool.get_config("relay")
    assert config is not None
    assert (config.permission_mode, config.command, config.backend_type) == ("allow_all", "/opt/bin/relay-acp", "acp")


@pytest.mark.usefixtures("adapter_engine")
def test_a_pool_writes_the_files_an_agent_reads_its_scripted_model_from_below_its_home(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setitem(SCRIPTED_AGENTS, "relay", _ADAPTER_SCRIPT)
    _on_path(monkeypatch, "relay", "relay-acp")
    api = FakeOpenAiChatApi()

    scripted_pool("relay", api, tmp_path)

    assert json.loads((tmp_path / ".relay" / "models.json").read_text()) == {"baseUrl": f"{api.base_url}/v1"}


@pytest.mark.usefixtures("adapter_engine")
def test_a_pool_run_as_an_account_writes_the_files_into_that_accounts_home(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setitem(SCRIPTED_AGENTS, "relay", _ADAPTER_SCRIPT)
    _on_path(monkeypatch, "relay", "relay-acp")
    account = tmp_path / "account"

    scripted_pool("relay", FakeOpenAiChatApi(), tmp_path, account_home=account)

    assert (account / "models.json").is_file()
    assert not (tmp_path / ".relay").exists()


@pytest.mark.usefixtures("adapter_engine")
def test_the_binary_started_for_an_agent_is_its_adapters_and_the_registered_agents_start_their_own(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _on_path(monkeypatch, "relay", "relay-acp", "qwen")

    assert agent_binary("relay") == "/opt/bin/relay-acp"
    assert agent_binary("qwen") == "/opt/bin/qwen"


@pytest.mark.parametrize("missing", ["relay", "relay-acp"])
@pytest.mark.usefixtures("adapter_engine")
def test_an_agent_missing_its_engine_or_its_adapter_is_skipped_and_fails_where_the_run_requires_it(
    missing: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _on_path(monkeypatch, *({"relay", "relay-acp"} - {missing}))

    with pytest.raises(pytest.skip.Exception, match=f"^{missing} CLI not installed"):
        agent_binary("relay")

    monkeypatch.setenv("MYRM_CONTRACT_REQUIRE_CLIS", "relay,relay-acp")
    with pytest.raises(pytest.fail.Exception, match=f"^the {missing} CLI is required"):
        agent_binary("relay")
