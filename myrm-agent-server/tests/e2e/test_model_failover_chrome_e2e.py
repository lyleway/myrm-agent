"""Chrome E2E: unreachable base model endpoint → configured fallback → WebUI failover progress + reply."""

from __future__ import annotations

import asyncio
import contextlib
import json
import socket
import sys
import time
from pathlib import Path

import pytest

_LIB = Path(__file__).resolve().parents[3] / "scripts" / "dev" / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

from cdp_chat.mcp_ui import McpChatSession  # noqa: E402
from cdp_chat.support import (  # noqa: E402
    config_write_mutex,
    fetch_config_value,
    get_e2e_api_url,
    get_e2e_ui_url,
    put_config_value,
    wait_e2e_provider_ready,
)
from cdp_chat.ui import chat_id_from_path  # noqa: E402
from dev_gate.contract import EvaluateIntent  # noqa: E402

from tests.support.chrome_mcp_e2e import open_mcp_page_async
from tests.support.e2e_provider_seed import (
    NONEXISTENT_MODEL_ID,
    infer_provider_id,
    strip_provider_prefix,
    upsert_provider,
)
from tests.support.e2e_runtime_guard import E2EResourceLedger, heartbeat_once
from tests.support.test_secrets import load_test_secrets

E2E_PROMPT = "只回复 OK"
TURN_WAIT_SEC = 300.0
# A refused connection is a transport failure the harness always treats as failoverable, while auth errors are
# permanent and every gateway words an unknown model its own way. A primary whose endpoint is a closed local
# port therefore exercises the real auto-switch path whatever the gateway of the fallback says.
_UNREACHABLE_PROVIDER_ID = "e2e-unreachable"

_PIN_BASIC_PRIMARY_JS = """(async () => {
  const bridge = window.__MYRM_E2E_CHAT__;
  if (!bridge?.pinBasicModelForE2e) {
    return { ok: false, err: 'no pinBasicModelForE2e' };
  }
  const sel = await bridge.pinBasicModelForE2e();
  return { ok: true, selection: sel };
})()"""

_FAILOVER_STEP_JS = """(() => {
  const store = window.__myrmChatStore?.getState?.();
  const msgs = store?.messages || [];
  for (const msg of msgs) {
    const steps = (msg.progressSteps?.length ? msg.progressSteps : msg.metadata?.progressSteps) || [];
    for (const step of steps) {
      const key = String(step.step_key || '');
      if (key === 'model_failover' || key.startsWith('model_failover_')) {
        return {
          ready: true,
          step_key: key,
          items: step.items || [],
        };
      }
    }
  }
  return { ready: false, msg_count: msgs.length };
})()"""

_ASSISTANT_OK_JS = """(() => {
  const store = window.__myrmChatStore?.getState?.();
  const msgs = store?.messages || [];
  for (let i = msgs.length - 1; i >= 0; i -= 1) {
    const msg = msgs[i];
    if (msg.role !== 'assistant' && msg.type !== 'assistant') continue;
    const text = String(msg.content || msg.text || '').trim();
    if (text.includes('OK')) {
      return { ready: true, snippet: text.slice(0, 120) };
    }
    return { ready: false, msg_count: msgs.length, last_assistant: text.slice(0, 120) };
  }
  return { ready: false, msg_count: msgs.length };
})()"""


def _enabled_models(config: dict[str, object], provider_id: str) -> list[object]:
    providers = config.get("providers")
    for provider in providers if isinstance(providers, list) else []:
        if isinstance(provider, dict) and str(provider.get("id")) == provider_id:
            models = provider.get("enabledModels")
            return models if isinstance(models, list) else []
    return []


def _closed_local_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _configure_failover_providers(api_url: str) -> dict[str, object]:
    """Store a primary whose endpoint refuses connections and the real LITE model as its fallback."""
    secrets = load_test_secrets()
    lite_model = secrets.lite_model
    assert lite_model and secrets.lite_api_key, "LITE_* missing in .env.test"

    lite_provider_id = infer_provider_id(lite_model)
    lite_model_id = strip_provider_prefix(lite_model)

    current = fetch_config_value("providers", api_url=api_url)
    providers = current.get("providers")
    provider_list = providers if isinstance(providers, list) else []

    provider_list = upsert_provider(
        [p for p in provider_list if isinstance(p, dict)],
        provider_id=_UNREACHABLE_PROVIDER_ID,
        model_id=NONEXISTENT_MODEL_ID,
        api_url=f"http://127.0.0.1:{_closed_local_port()}/v1",
        api_key="e2e-unreachable-key",
    )
    provider_list = upsert_provider(
        provider_list,
        provider_id=lite_provider_id,
        model_id=lite_model_id,
        api_url=secrets.lite_base_url,
        api_key=secrets.lite_api_key,
    )

    base_primary = {"providerId": _UNREACHABLE_PROVIDER_ID, "model": NONEXISTENT_MODEL_ID}
    base_fallback = {"providerId": lite_provider_id, "model": lite_model_id}
    dmc = dict(current.get("defaultModelConfig") or {})
    dmc["baseModel"] = {
        "primary": base_primary,
        "fallback": base_fallback,
        "temperature": 0.7,
        "modelKwargs": {},
    }
    dmc["liteModel"] = {
        "primary": dict(base_fallback),
        "fallback": None,
        "temperature": 0.7,
    }

    merged: dict[str, object] = {
        **current,
        "providers": provider_list,
        "defaultModelConfig": dmc,
        "customModelInfo": current.get("customModelInfo") or {},
    }
    put_config_value("providers", merged, api_url=api_url)
    return merged


def _base_url() -> str:
    return str(get_e2e_ui_url()).rstrip("/")


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
@pytest.mark.asyncio
async def test_chrome_ui_model_failover_primary_to_fallback(
    e2e_resource_ledger: E2EResourceLedger,
) -> None:
    """Unreachable primary endpoint; WebUI chat must failover, show progress, and still reply OK."""
    api_url = get_e2e_api_url()
    if not wait_e2e_provider_ready(api_url=api_url, timeout_sec=120.0):
        pytest.fail(
            "Provider config not ready for live failover E2E — run via ./myrm-dev test -m chrome_e2e after ./myrm-dev ready --chrome"
        )

    backup = fetch_config_value("providers", api_url=api_url)
    try:
        # R2: the unreachable-primary seed must stay authoritative for the whole
        # flow. A parallel peer's preflight seed would otherwise overwrite it
        # mid-flow. A per-key mutex keeps the seed authoritative, with no re-seed race.
        with config_write_mutex("providers", wait_sec=900.0):
            merged = _configure_failover_providers(api_url)
            print(
                f"E2E_FAILOVER_MERGED: provider={_UNREACHABLE_PROVIDER_ID} "
                f"enabled={json.dumps(_enabled_models(merged, _UNREACHABLE_PROVIDER_ID))}"
            )
            if not wait_e2e_provider_ready(api_url=api_url, timeout_sec=30.0):
                pytest.fail("Provider readiness failed after failover seed")
            seeded_state = fetch_config_value("providers", api_url=api_url)
            seeded_primary = ((seeded_state.get("defaultModelConfig") or {}).get("baseModel") or {}).get("primary") or {}
            seeded_enabled = _enabled_models(seeded_state, _UNREACHABLE_PROVIDER_ID)
            primary_seeded = (
                seeded_primary.get("providerId") == _UNREACHABLE_PROVIDER_ID
                and str(seeded_primary.get("model")) == NONEXISTENT_MODEL_ID
                and NONEXISTENT_MODEL_ID in seeded_enabled
            )
            print(
                f"E2E_FAILOVER_SEED_VERIFY: primary={seeded_primary.get('providerId')}/{seeded_primary.get('model')} "
                f"enabled={json.dumps(seeded_enabled)} seeded={primary_seeded}"
            )
            if not primary_seeded:
                pytest.fail("Failover primary seed was not authoritative after mutexed seed")

            async def run_flow(chat: McpChatSession) -> None:
                ui_base = _base_url()
                await chat.bootstrap(ui_base, navigate=False, timeout_sec=180.0)
                await chat.click_new_chat()
                pin_raw = await chat.evaluate(
                    _PIN_BASIC_PRIMARY_JS,
                    intent=EvaluateIntent.AGENT_SUBMIT,
                )
                pin_state = pin_raw if isinstance(pin_raw, dict) else json.loads(str(pin_raw))
                assert pin_state.get("ok") is True, pin_state
                selection = pin_state.get("selection")
                assert isinstance(selection, dict), pin_state
                assert str(selection.get("model") or "") == NONEXISTENT_MODEL_ID, pin_state
                send_result = await chat.send_message(
                    E2E_PROMPT,
                    E2E_PROMPT,
                    skip_model_sync=True,
                )
                chat_id = (
                    str(send_result.get("started", {}).get("chatId") or send_result.get("submit", {}).get("chatId") or "").strip()
                    or None
                )

                async def _poll_failover_step() -> dict[str, object] | None:
                    deadline = time.monotonic() + TURN_WAIT_SEC
                    while time.monotonic() < deadline:
                        raw = await chat.evaluate(
                            _FAILOVER_STEP_JS,
                            intent=EvaluateIntent.SYNC_PROBE,
                        )
                        state = raw if isinstance(raw, dict) else json.loads(str(raw))
                        if state.get("ready") is True:
                            return state
                        await asyncio.sleep(0.5)
                    return None

                failover_task = asyncio.create_task(_poll_failover_step())

                async def _wait_failover_and_ok() -> tuple[dict[str, object], dict[str, object] | None]:
                    deadline = time.monotonic() + TURN_WAIT_SEC
                    last_main: dict[str, object] = {}
                    while time.monotonic() < deadline:
                        ok_raw = await chat.evaluate(
                            _ASSISTANT_OK_JS,
                            intent=EvaluateIntent.SYNC_PROBE,
                        )
                        ok_dict = ok_raw if isinstance(ok_raw, dict) else json.loads(str(ok_raw))
                        raw_failover = await chat.evaluate(
                            _FAILOVER_STEP_JS,
                            intent=EvaluateIntent.SYNC_PROBE,
                        )
                        failover_state = raw_failover if isinstance(raw_failover, dict) else json.loads(str(raw_failover))
                        bridge = await chat._bridge_turn_snapshot()
                        streaming = isinstance(bridge, dict) and bridge.get("isStreaming") is True
                        last_main = await chat.main_state(E2E_PROMPT, intent=EvaluateIntent.BRIDGE_POLL)
                        if (
                            ok_dict.get("ready") is True
                            and failover_state.get("ready") is True
                            and not streaming
                            and not last_main.get("sending")
                        ):
                            return last_main, failover_state
                        await asyncio.sleep(0.5)
                    return last_main, None

                after_turn, failover_state_early = await _wait_failover_and_ok()
                if failover_state_early is None:
                    failover_state_early = await failover_task
                else:
                    failover_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await failover_task
                failover_state = failover_state_early
                if str(after_turn.get("path", "")).startswith("/settings"):
                    pytest.fail(f"Send redirected to settings: {after_turn}")

                resolved_chat_id = chat_id
                if not resolved_chat_id:
                    href = str(after_turn.get("url") or "")
                    resolved_chat_id = chat_id_from_path(href.split("?", 1)[0])

                if resolved_chat_id:
                    e2e_resource_ledger.register("chat", resolved_chat_id)
                heartbeat_once()

                assert failover_state is not None, "Expected model_failover progress step in WebUI after primary model failure"
                step_key = str(failover_state.get("step_key") or "")
                assert step_key.startswith("model_failover"), failover_state

                ok_state = await chat.evaluate(
                    _ASSISTANT_OK_JS,
                    intent=EvaluateIntent.SYNC_PROBE,
                )
                ok_dict = ok_state if isinstance(ok_state, dict) else json.loads(str(ok_state))
                assert ok_dict.get("ready") is True, (
                    f"Expected assistant OK after fallback; state={ok_dict!r} failover={failover_state!r}"
                )

            page_session = await open_mcp_page_async(
                _base_url(),
                request_timeout_sec=180.0,
                timeout_ms=120_000,
            )
            try:
                await run_flow(McpChatSession(page_session.client, page_session.page))
            finally:
                await page_session.aclose()
    finally:
        if isinstance(backup, dict) and backup:
            put_config_value("providers", backup, api_url=api_url)
