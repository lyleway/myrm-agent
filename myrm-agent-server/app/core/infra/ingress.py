"""Public Ingress Resolver Core.

[INPUT]
- app.config.settings::settings (POS: 应用配置与环境变量)
- app.core.channel_bridge.config_loader::load_user_config_entry (POS: 用户配置加载)
- app.core.infra.lan_link::resolve_lan_link_base (POS: 前端对同一局域网开放时，手机可直达的本机局域网地址)

[OUTPUT]
- get_public_ingress_base_url: 解析公网 Ingress 基础 URL
- resolve_public_link_base: 他人或其他设备要打开的链接（分享、IM 按钮）的公网 base：在线隧道优先，其次 Ingress，最后 fallback
- resolve_mobile_link_base: 手机要打开的链接（配对二维码、桌面端给出的手机控制页与接管链接）的 base：已连上的自托管中继优先，其次在线隧道与 Ingress，再次同一 Wi-Fi 下可直达的本机局域网地址，最后 fallback
- invalidate_public_ingress_cache: 配置变更后失效缓存

[POS]
公网 Ingress 单一解析入口。供 Middleware、Webhook、Connect API 与前端 resolver 复用。
Users configure publicIngressBaseUrl manually (cpolar, NATAPP, frp, cloud hosting, etc.).
Links meant to be opened elsewhere resolve through ``resolve_public_link_base`` only, so they all point to the address
that is reachable at that moment. The self-hosted relay serves only the mobile control pages, so only links to those
may use it (``resolve_mobile_link_base``); a share or an artifact link pointing at it would open a refusal page.
The local network address is the last resort for those pages only, and only while the frontend answers on it: a phone
on the same Wi-Fi can reach it, while a share or an artifact link must work for people who are not on this network.
"""

from __future__ import annotations

import logging
import time

from app.config.settings import settings
from app.core.channel_bridge.config_loader import load_user_config_entry
from app.core.infra.lan_link import resolve_lan_link_base

logger = logging.getLogger(__name__)

_CACHE_TTL_SECONDS = 30.0
_cached_url: str | None = None
_cached_at: float = 0.0
_cached_cp_env: str = ""


def invalidate_public_ingress_cache() -> None:
    """Drop cached ingress URL after personalSettings or CP env changes."""
    global _cached_url, _cached_at, _cached_cp_env
    _cached_url = None
    _cached_at = 0.0
    _cached_cp_env = ""


async def get_public_ingress_base_url() -> str:
    """Get the computed public ingress base URL.

    Priority:
    1. CP_PUBLIC_INGRESS_URL (from SaaS Control Plane env injection)
    2. UserConfig.personalSettings.publicIngressBaseUrl (from user configuration)
    3. Empty string (fallback to local generation in frontend or standard proxy headers)

    Uses ``load_user_config_entry`` instead of ``load_user_configs`` so ingress
    resolution never requires a configured LLM provider (onboarding/readiness paths).

    Results are cached briefly so AuthMiddleware does not open a DB connection on
    every API request during SPA init bursts.

    Returns:
        The resolved URL without trailing slashes, or an empty string.
    """
    global _cached_url, _cached_at, _cached_cp_env

    cp_env = settings.cp_public_ingress_url or ""
    now = time.monotonic()
    if _cached_url is not None and _cached_cp_env == cp_env and (now - _cached_at) < _CACHE_TTL_SECONDS:
        return _cached_url

    url = cp_env
    if not url:
        personal = await load_user_config_entry("personalSettings")
        configured = personal.get("publicIngressBaseUrl") if personal else None
        url = configured if isinstance(configured, str) else ""

    url = url.strip()
    if url.endswith("/"):
        url = url[:-1]

    _cached_url = url
    _cached_at = now
    _cached_cp_env = cp_env
    return url


async def resolve_public_link_base(fallback: str = "") -> str:
    """Resolve the base of links that other people or devices open (shares, IM buttons), else ``fallback``.

    A running quick tunnel is the address reachable right now, so it wins over the configured ingress, which may still
    hold the address of an earlier tunnel run. ``fallback`` applies when neither exists (chat shares pass the request
    origin); a resolution failure degrades to it instead of surfacing a 500 to callers.
    """
    # Imported here: the remote_access package imports modules that read this one.
    from app.remote_access.tunnel_manager import TunnelState, get_tunnel_manager

    tunnel = get_tunnel_manager().status()
    if tunnel.state == TunnelState.RUNNING and tunnel.public_url:
        return tunnel.public_url.rstrip("/")
    try:
        ingress = await get_public_ingress_base_url()
    except Exception as exc:
        logger.warning("Failed to resolve public ingress base for outbound link: %s", exc)
        return fallback
    return ingress or fallback


async def resolve_mobile_link_base(fallback: str = "") -> str:
    """Resolve the base of links a phone opens to reach the mobile control pages (the pairing QR, the control and takeover links).

    A connected self-hosted relay wins: it is the path the owner chose on purpose, it does not change address between
    runs, and it carries only end-to-end encrypted traffic. Next comes ``resolve_public_link_base`` (a running tunnel,
    then the configured ingress), which reaches the phone on any network. Last is this machine's own address on the
    local network, for a phone on the same Wi-Fi, and only while the frontend answers there. ``fallback`` applies when
    none of them exists.
    """
    # Imported here: the remote_access package imports modules that read this one.
    from app.remote_access.relay import get_relay_manager

    relay = get_relay_manager().link_base()
    if relay:
        return relay
    public = await resolve_public_link_base()
    if public:
        return public
    return await resolve_lan_link_base() or fallback


__all__ = [
    "get_public_ingress_base_url",
    "invalidate_public_ingress_cache",
    "resolve_mobile_link_base",
    "resolve_public_link_base",
]
