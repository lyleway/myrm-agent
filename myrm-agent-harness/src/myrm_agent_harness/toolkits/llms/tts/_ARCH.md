# tts/

## Overview

Audio generation module — symmetric with `llms/image/` and `llms/video/`.
Provides text-to-speech via ElevenLabs and Volcengine
(Doubao-TTS / Seed-Audio) with Unified Tool Gateway billing and BYOK
fallback. Volcengine endpoints are not proxied by the gateway and always
connect directly. OpenAI is not a provider: its replacement path is a realtime session protocol, not the text-in,
audio-file-out shape this module delivers; reopen when the product wants realtime voice output and that protocol can
still deliver a file.

## File Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| `models.py` | Config | `TTSConfig` (provider, model and voice are required), `TTSResult`, `MediaMeta`, `MediaCallback`, `SUPPORTED_TTS_PROVIDERS` | — |
| `generator.py` | Core | `AsyncTTSEngine` — HTTP + gateway failover (a gateway failure that billed nothing repeats the request over the user's own key without spending a retry; the failure is classified by `_media_shared/upstream_failures.py`); stores the audio once through the media callback (fail-closed, never retried) | ✅ |
| `volcengine.py` | Core | Volcengine speech request build + response parse (Doubao-TTS v1 / Seed-Audio v3) | ✅ |
| `__init__.py` | Package | Generic engine exports | — |

## Layering

| Export | Role |
|--------|------|
| `AsyncTTSEngine` + `TTSConfig` | Primary generic API — usable without LangChain |

LangChain adapter: `myrm-agent-server/app/ai_agents/media_tools/tts_agent_tool.py`.

Channel outbound TTS (`myrm-agent-server/app/channels/voice/tts/`) is **business layer** — not part of this module.
