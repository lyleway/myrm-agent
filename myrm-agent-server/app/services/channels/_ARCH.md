# services/channels/

## Overview

Business-layer helpers for optional channel SDK installation and post-install gateway registration.

## File Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| `dependency_install.py` | Core | Lazy pip install via harness `lazy_deps`; preflight before enable | ✅ |
| `cp_egress_client.py` | Core | Sandbox-to-CP outbound bridge; success requires CP `message_id` in response; `should_route_via_control_plane(channel)` is true on a sandbox instance for the hosted channels, whatever the inbound message was | ✅ |
| `sdk_registration.py` | Core | Hot-register a DISABLED channel on the bus on demand (constructs spec-less providers such as WhatsApp/WeChat directly, builds credentialed ones from the DB) and merge diagnostic issues | ✅ |
| `credential_reload.py` | Core | `CREDENTIAL_KEY_TO_CHANNEL` (derived from the channel registry's `ChannelSpec.config_key` metadata) and `reload_channel_credentials`: rebuild the channel from its saved credentials and swap it into the gateway (a failed swap is raised to the caller); `reload_saved_channel_credentials` applies every credentials key of an already-stored batch (`POST /config/sync`) and only logs a failed swap, so one channel neither fails the stored batch nor holds back the others; every provider that declares credentials needs its key in the registry metadata (checked by `tests/services/channels/test_credential_hot_register.py`) | ✅ |

## Dependencies

- `dependency_install.py` → `myrm_agent_harness.runtime.deps.lazy_deps`, `app.channels.providers.registry`
- Optional capability extras (e.g. WeChat voice `platform.wechat-silk`) install via explicit Settings action; WARNING issues do not block channel enable.
- `sdk_registration.py` → `app.channels.core.factory`, `app.core.channel_bridge`
- `credential_reload.py` → `app.channels.providers.registry`, `app.channels.core.credentials`, `app.core.channel_bridge`
- `api/channels/router/channels.py` → both modules above; `api/channels/router/common.py` → `sdk_registration.py`
- `api/config/routes/crud.py` (`PUT /config/{key}` and `POST /config/sync`), `api/channels/instances_credentials.py` and `api/channels/feishu_register.py` → `credential_reload.py`
