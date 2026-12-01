"""Make a saved or removed setting take effect in the running process, whichever path wrote it.

Some settings feed state the whole process holds: the personal settings publish the privacy policy, and the providers feed
the platform dedup LLM and the memory managers built from them. Every writer ends in ``ConfigService.set`` or ``delete``,
so those two call this and no writer has to remember it.

[INPUT]
- app.core.security.privacy_policy_sync::sync_privacy_policy (POS: Server-side bridge from the personal settings to the harness outbound privacy guard.)
- app.core.channel_bridge.config_cache::invalidate_user_configs_cache / await_memory_manager_config_invalidation (POS: Business-layer config caching. Simple dict + timestamp implementation.)

[OUTPUT]
- apply_runtime_effects: run the effects of a committed write of ``config_key`` (``value`` is None after a delete): the
  personal settings re-publish the privacy policy; the providers drop what was derived from the previous config, so the
  next use rebuilds it on the new one

[POS]
Runtime hook of the config store, called once the row is committed and its session released. A privacy policy that fails
to publish is raised, because a save that silently leaves privacy unenforced must not look like it took. A failed refresh of
what the providers fed is logged: the setting is already saved, and raising would report a save that took as failed or
abort the import wizard half way through.
The refresh closes the managers even while a request holds one: that request's later memory writes meet a closed
manager, and the next request builds a new one. The caches live in the process, so a second server process is not told.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


async def apply_runtime_effects(config_key: str, value: dict[str, object] | None) -> None:
    """Apply the process-wide effects of ``config_key`` having been saved (or, with ``value`` None, removed)."""
    if config_key == "personalSettings":
        from app.core.security.privacy_policy_sync import sync_privacy_policy

        sync_privacy_policy(value)
    elif config_key == "providers":
        await _drop_state_derived_from_providers()


async def _drop_state_derived_from_providers() -> None:
    """Drop the config copy, the platform dedup LLM and the memory managers that were built from the previous providers.

    The config copy goes first: a manager rebuilt the moment the old ones close resolves the dedup LLM through it, and
    would otherwise read the previous providers again for up to the cache's lifetime. The managers are closed last and
    only they: the embedded vector stores and the cascade manager do not depend on the providers.
    """
    try:
        from app.core.channel_bridge.config_cache import (
            await_memory_manager_config_invalidation,
            invalidate_user_configs_cache,
        )

        invalidate_user_configs_cache()
        await await_memory_manager_config_invalidation()
    except Exception:
        logger.warning("Dropping the state derived from the saved providers failed", exc_info=True)
