"""The real ACP agents still answer ``initialize`` with what the runtime negotiates. Offline: no login, no model.

Each agent is started the way ``AcpRuntime`` starts one (through its adapter when its contract names one) and asked the
same ``initialize`` question; the answer is judged by ``handshake_gaps``, whose sensitivity is pinned in
``test_acp_contract_judge.py``. An agent whose contract names a floor must also say its version in the form the runtime
reads, or the floor would stop judging without anyone noticing.

Run with ``-m integration``. An agent that is not installed skips its test, unless ``MYRM_CONTRACT_REQUIRE_CLIS`` names it.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from acp import PROTOCOL_VERSION, spawn_agent_process
from acp.schema import Implementation, InitializeResponse

from myrm_agent_harness.toolkits.acp.drivers import all_drivers, driver_for
from myrm_agent_harness.toolkits.acp.runtime.acp.callback import AcpCallbackHandler, client_capabilities
from myrm_agent_harness.toolkits.acp.runtime.acp.startup import require_supported_version, said_version, version_key
from myrm_agent_harness.toolkits.acp.types import RuntimeConfig
from tests.toolkits.acp.acp_contract import ACP_ARGS, handshake_gaps
from tests.toolkits.acp.cli_contract import agent_binary, probe_env

pytestmark = pytest.mark.integration

_HANDSHAKE_TIMEOUT_SECONDS = 90
_WITH_A_FLOOR = sorted(spec.backend for spec in all_drivers() if spec.minimum_version is not None)


async def _initialize(agent: str, home: Path) -> InitializeResponse:
    binary = agent_binary(agent)
    handler = AcpCallbackHandler(RuntimeConfig(backend_type="acp", command=binary), agent=binary, workspace=str(home))
    async with asyncio.timeout(_HANDSHAKE_TIMEOUT_SECONDS):
        async with spawn_agent_process(
            handler,
            binary,
            *ACP_ARGS[agent],
            env=probe_env(home),
            cwd=str(home),
        ) as (connection, _):
            # The same client capabilities ``AcpRuntime`` declares.
            return await connection.initialize(
                protocol_version=PROTOCOL_VERSION,
                client_capabilities=client_capabilities(),
                client_info=Implementation(name="myrm-acp-client", version="1.0.0"),
            )


@pytest.mark.parametrize("agent", sorted(ACP_ARGS))
async def test_the_agent_still_answers_initialize_with_what_the_runtime_negotiates(agent: str, tmp_path: Path) -> None:
    init = await _initialize(agent, tmp_path)

    assert handshake_gaps(agent, init, protocol_version=PROTOCOL_VERSION) == []


@pytest.mark.parametrize("agent", _WITH_A_FLOOR)
async def test_an_agent_with_a_floor_says_its_version_the_way_the_runtime_reads_it(agent: str, tmp_path: Path) -> None:
    init = await _initialize(agent, tmp_path)
    said = said_version(init)

    assert version_key(said) is not None, f"{agent} says its version as {said!r}"
    # The version installed here is at or above the floor (exactly at it in the floor job), so it is not refused.
    require_supported_version(init, driver_for(agent), agent)
