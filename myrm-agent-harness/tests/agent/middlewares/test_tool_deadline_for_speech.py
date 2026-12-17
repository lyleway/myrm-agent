"""Speech synthesis gets the media deadline, which stays above the provider's own HTTP timeout.

The executor cuts a call that outlives its deadline and runs it again, so a deadline below the timeout the provider
keeps for its generative models would cut a synthesis that is still in order and start it over.
"""

from __future__ import annotations

from myrm_agent_harness.agent.middlewares.tooling._tool_helpers import get_tool_timeout
from myrm_agent_harness.toolkits.llms.tts.models import TTSConfig
from myrm_agent_harness.toolkits.llms.tts.volcengine import resolve_volcengine_timeout


def test_tts_generate_gets_the_media_deadline() -> None:
    assert get_tool_timeout("tts_generate") == 300.0


def test_the_tts_deadline_stays_above_the_volcengine_timeout_floor() -> None:
    config = TTSConfig(provider="volcengine", model="seed-tts", voice="v1", timeout_seconds=60)
    provider_timeout = resolve_volcengine_timeout(config).read

    assert provider_timeout is not None
    assert get_tool_timeout("tts_generate") > provider_timeout
