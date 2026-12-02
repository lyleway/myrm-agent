"""A live backend with the voice feature on, and a chat bound to an agent that follows a one-line brief.

[INPUT]
- tests.support.chrome_mcp_e2e (POS: the private backend's URL and JSON over HTTP)
- tests.support.e2e_provider_seed (POS: the model of ``.env.test`` as the backend's provider)
- tests.support.hitl_live_e2e (POS: pins the saved approval mode of the private backend)

[OUTPUT]
- prepare_voice_backend: seeds the provider, completes onboarding and turns the voice feature on
- create_agent_chat: an agent that follows ``system_prompt`` with no tools, and a web chat bound to it

[POS]
Shared by the live voice E2E modules whose agent only has to say one thing: tests/e2e/test_realtime_background_locale_live_e2e.py
and tests/e2e/test_voice_short_sentence_live_e2e.py. The slow, tool-using agent of the handoff scenarios is in
tests/support/voice_handoff_live.py.
"""

from __future__ import annotations

import uuid

from cdp_chat.support import ensure_e2e_onboarding_complete, wait_e2e_provider_ready

from tests.support.chrome_mcp_e2e import http_json
from tests.support.e2e_provider_seed import seed_live_e2e_providers
from tests.support.hitl_live_e2e import pin_private_hitl_mode


def prepare_voice_backend(api: str) -> None:
    """Make the private backend at ``api`` ready for a voice turn: a working provider, onboarding done, voice switched on."""
    seed_live_e2e_providers(api)
    assert wait_e2e_provider_ready(api_url=api, timeout_sec=120.0, poll_interval_sec=2.0), "provider not ready"
    ensure_e2e_onboarding_complete(api_url=api)
    pin_private_hitl_mode(api)
    http_json("POST", f"{api}/api/v1/features/voice_interaction/toggle", {"enabled": True})


def create_agent_chat(api: str, system_prompt: str, *, name: str) -> tuple[str, str]:
    """An agent with no tools that follows ``system_prompt``, and a web chat bound to it, as ``(agent_id, chat_id)``."""
    created = http_json(
        "POST",
        f"{api}/api/v1/user-agents",
        {
            "name": name,
            "description": "Live E2E: an agent that says one thing",
            "system_prompt": system_prompt,
            "skill_ids": [],
            "mcp_ids": [],
            "enabled_builtin_tools": [],
            "security_overrides": {},
        },
    )
    assert isinstance(created, dict), created
    data = created.get("data")
    agent_id = data.get("id") if isinstance(data, dict) else created.get("id")
    assert isinstance(agent_id, str) and agent_id, created

    chat_id = f"voice{uuid.uuid4().hex[:8]}"
    http_json(
        "POST",
        f"{api}/api/v1/chats/",
        {"chat_id": chat_id, "title": name, "agent_id": agent_id, "action_mode": "agent", "messages": []},
    )
    return agent_id, chat_id
