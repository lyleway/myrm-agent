"""Browser Context creation with emulation and domain filtering.


[INPUT]
- patchright.async_api::Browser (POS: Patchright browser instance)
- patchright.async_api::BrowserContext (POS: Patchright browser context)
- .emulation::EmulationConfig (POS: browser environment emulation config with type safety and parameter validation)
- .config::ResourceBlockConfig (POS: resource blocking config)
- .egress_guard::EgressGuard (POS: loopback proxy that lets a context connect only to addresses the SSRF policy admits)
- domain_filter::DomainAllowlist, DomainBlocklist, install_domain_filter (POS: domain filtering and resource blocking)
- spa_tracker::get_spa_tracker_script (POS: loader of the page-side SPA tracker script that every context carries)
- .stealth::get_stealth_script (POS: stealth anti-detection JS script loader)

[OUTPUT]
- ContextFactory: context creation factory class

[POS]
Dedicated to BrowserContext creation and configuration, including:
1. Selecting launch parameters based on ContextType
2. Setting global default timeout (_DEFAULT_TIMEOUT_MS, covers all page operations)
3. Applying EmulationConfig (geolocation/timezone/locale/permissions etc.) with fallback to default_emulation
4. Syncing Accept-Language header with EmulationConfig.locale to prevent fingerprint mismatch
5. Installing resource blocking (image/font/media/ad-domains) independently of domain allowlist
6. Installing DomainAllowlist security filter (CSP + JS hardening + CDP audit) when allowlist provided
7. Forwarding the session's ``allow_private_networks`` policy to the installed HTTP filter, so private-address
   handling follows the session's choice whether or not a domain list or resource blocking is attached
8. Registering the SPA tracker (every context) and, in STEALTH mode, 13 anti-detection JS scripts (patchright's own CDP
patches plus ``stealth.js``) as init scripts: the browser runs them in every document of the context before the
page's own scripts, whatever fetched the document (a popup that keeps its opener may run its first script first)
9. Refusing downloads by default (``accept_downloads=False`` in every context kind): the browser would otherwise keep
   every file a page starts in its temp dir until the context closes, so only a context whose owner passes
   ``accept_downloads=True`` (a ``BrowserSession`` with a download manager) keeps any
10. Contexts in the user's own browser, reached through the extension (``extension_attached=True``): the browser keeps
    its window size, network, identity and certificate checks. No viewport, proxy, header, user-agent, emulation,
    permission, certificate or stealth override is applied, because the extension's debugger refuses some of them
    and the rest would change the user's own tab
11. Connecting through the egress guard (``guard_egress=True``, a browser the pool launched itself) when the factory has
    one, no proxy applies and the context's policy keeps private networks closed: the context's proxy is the guard's
    loopback SOCKS5 proxy, so every connection of the page goes only to addresses the SSRF policy admitted. The first
    such context first proves that the browser honors it
12. Verifying certificates by default (``ignore_https_errors=False`` in every context kind except the extension
    contexts of item 10, which keep the user's browser settings): a page whose certificate the browser would refuse
    fails to load. Only a factory built with ``ignore_https_errors=True`` (the operator's opt-in, carried by
    ``BrowserConfig.ignore_https_errors``), or a context whose owner passes ``ignore_https_errors`` through
    ``extra_kwargs``, opens such a page
"""

from __future__ import annotations

import logging
import platform
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from patchright.async_api import Browser, BrowserContext

    from myrm_agent_harness.toolkits.browser.domain_filter import DomainAllowlist, DomainBlocklist

    from .config import ResourceBlockConfig
    from .egress_guard import EgressGuard
    from .emulation import EmulationConfig
    from .proxy import ProxyPool

logger = logging.getLogger(__name__)

_DEFAULT_TIMEOUT_MS = 30000  # global default timeout, overrides all page operations (evaluate/click/goto etc.)
_STEALTH_TYPE = "stealth"  # ContextType.STEALTH.value — avoid circular import
# create_context kwargs consumed by this factory; never forwarded to Browser.new_context().
_POLICY_KWARGS = frozenset({"domain_allowlist", "domain_blocklist", "resource_block", "allow_private_networks"})

# What a context in the user's own browser asks for: nothing beyond refusing downloads. ``no_viewport`` leaves the page
# at the window's own size instead of resizing it inside the user's window.
_EXTENSION_CONTEXT_OPTIONS: dict[str, object] = {"no_viewport": True, "accept_downloads": False}

_DEFAULT_CONTEXT_OPTIONS: dict[str, object] = {
    "viewport": {"width": 1920, "height": 1080},
    # The browser's own default saves every download a page starts and holds it until the context closes. A
    # context keeps downloads only when its owner, who has a download manager to judge them, asks for it.
    "accept_downloads": False,
    "extra_http_headers": {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.8,en-US;q=0.5,en;q=0.3",
        "Accept-Encoding": "gzip, deflate, br",
        "Cache-Control": "max-age=0",
        "DNT": "1",
        "Connection": "keep-alive",
        "Upgrade-Insecure-Requests": "1",
    },
}

_CHROME_VERSION = "147.0.0.0"

_PLATFORM_UA: dict[str, str] = {
    "Darwin": f"Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{_CHROME_VERSION} Safari/537.36",
    "Linux": f"Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{_CHROME_VERSION} Safari/537.36",
    "Windows": f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{_CHROME_VERSION} Safari/537.36",
}

_STEALTH_CONTEXT_OPTIONS: dict[str, object] = {
    **_DEFAULT_CONTEXT_OPTIONS,
    "user_agent": _PLATFORM_UA.get(platform.system(), _PLATFORM_UA["Linux"]),
}


def _sync_accept_language(ctx_opts: dict[str, object], locale: str) -> None:
    """Align Accept-Language header with the configured locale.

    Playwright natively maps ``locale`` to ``Accept-Language``, but our
    explicit ``extra_http_headers`` overrides that mapping.  When a locale
    is set (e.g. ``ja-JP``), derive an Accept-Language value that matches
    so anti-fraud systems see consistent fingerprints.

    Creates a shallow copy of the headers dict to avoid mutating the
    module-level ``_DEFAULT_CONTEXT_OPTIONS`` (shallow dict copy shares
    nested objects by reference).
    """
    headers = ctx_opts.get("extra_http_headers")
    if not isinstance(headers, dict):
        return
    lang = locale.split("-")[0]
    if lang == locale:
        accept = f"{locale};q=1"
    else:
        accept = f"{locale},{lang};q=0.9"
    headers = {**headers, "Accept-Language": accept}
    ctx_opts["extra_http_headers"] = headers


class ContextFactory:
    """Factory for creating and configuring BrowserContext instances."""

    def __init__(
        self,
        proxy_pool: ProxyPool | None = None,
        default_emulation: EmulationConfig | None = None,
        egress_guard: EgressGuard | None = None,
        *,
        ignore_https_errors: bool = False,
    ) -> None:
        """Initialize context factory.

        Args:
            proxy_pool: Proxy pool for rotation and sticky sessions
            default_emulation: Fallback emulation config applied when caller
                does not pass an explicit ``emulation`` to ``create_context``.
                Used by BrowserPoolConfig to provide default permissions
                (e.g. clipboard-read/write) across all contexts.
            egress_guard: Connection guard that the contexts of ``create_context(..., guard_egress=True)`` connect
                through; a context that has a proxy of its own (the pool's or an explicit one) keeps it.
            ignore_https_errors: Let every context except an extension-attached one open pages whose certificate the
                browser would refuse. A context whose ``extra_kwargs`` carry ``ignore_https_errors`` keeps its own value.

        """
        self._proxy_pool = proxy_pool
        self._default_emulation = default_emulation
        self._egress_guard = egress_guard
        self._ignore_https_errors = ignore_https_errors

    async def create_context(
        self,
        browser: Browser,
        context_type: str,
        emulation: EmulationConfig | None = None,
        extra_kwargs: dict[str, object] | None = None,
        context_key: str | None = None,
        *,
        extension_attached: bool = False,
        guard_egress: bool = False,
    ) -> BrowserContext:
        """Create a new BrowserContext with specified configuration.

        Args:
            browser: Browser instance to create context from
            context_type: Context type (CRAWL/AGENT/STEALTH)
            emulation: Environment emulation config (geolocation/timezone/locale)
            extra_kwargs: Additional BrowserContext parameters (e.g., record_video_dir)
                Special keys (not passed to new_context):
                - domain_allowlist (DomainAllowlist): domain filtering
                - domain_blocklist (DomainBlocklist): always-blocked domains
                - resource_block (ResourceBlockConfig): resource type blocking
                - allow_private_networks (bool): let the HTTP filter pass loopback/private targets
            context_key: Unique context identifier for proxy sticky session binding.
                When provided, same context_key always gets the same proxy.
                Falls back to context_type if not provided.
            extension_attached: The browser is the user's own, reached through the extension; the context asks
                for no emulation, viewport, proxy, certificate or permission override.
            guard_egress: The browser is one the pool launched itself, so the context may connect through the egress
                guard (when the factory has one, the context has no proxy of its own and its policy does not
                allow private networks).

        Returns:
            Configured BrowserContext instance with 30s default timeout

        Raises:
            EgressGuardError: The browser does not route its connections through the egress guard.
            Exception: If context creation or domain filter installation fails

        Note:
            All page operations (evaluate, click, goto, etc.) inherit the 30s timeout.

        """
        ctx_opts = self._build_context_options(
            context_type, emulation, extra_kwargs, context_key, extension_attached=extension_attached
        )
        policy = extra_kwargs or {}
        domain_allowlist = cast("DomainAllowlist | None", policy.get("domain_allowlist"))
        domain_blocklist = cast("DomainBlocklist | None", policy.get("domain_blocklist"))
        resource_block = cast("ResourceBlockConfig | None", policy.get("resource_block"))
        allow_private_networks = bool(policy.get("allow_private_networks"))
        if (
            guard_egress
            and self._egress_guard is not None
            and not (extension_attached or allow_private_networks or "proxy" in ctx_opts)
        ):
            await self._egress_guard.verify_routing(browser)
            ctx_opts["proxy"] = await self._egress_guard.start()

        try:
            context = await browser.new_context(**ctx_opts)  # type: ignore[arg-type]
        except Exception as e:
            error_str = str(e)
            if "Unknown permission" in error_str:
                # Extract the permission name from the error string (e.g. "Unknown permission: clipboard-read")
                perm = error_str.split("Unknown permission:")[-1].strip()
                logger.warning(f"Browser doesn't support {perm} permission, retrying without it")
                if "permissions" in ctx_opts and isinstance(ctx_opts["permissions"], list):
                    if perm in ctx_opts["permissions"]:
                        ctx_opts["permissions"].remove(perm)
                    # Also try removing clipboard-write if it's there, as it often fails together with clipboard-read
                    if "clipboard-write" in ctx_opts["permissions"]:
                        ctx_opts["permissions"].remove("clipboard-write")
                context = await browser.new_context(**ctx_opts)  # type: ignore[arg-type]
            else:
                raise
        context.set_default_timeout(_DEFAULT_TIMEOUT_MS)

        # The origin log starts before the context opens a page, so it records every navigation of the context
        from myrm_agent_harness.toolkits.browser.session.origin_visits import track_origin_visits

        track_origin_visits(context)

        # The tracker goes into EVERY context: the post-action settle and the SPA-stable probe read its state
        from myrm_agent_harness.toolkits.browser.spa_tracker import get_spa_tracker_script

        tracker_script = get_spa_tracker_script()
        if tracker_script:
            await context.add_init_script(tracker_script)

        if context_type == _STEALTH_TYPE and not extension_attached:
            await self._apply_stealth(context)

        if domain_allowlist or domain_blocklist or resource_block:
            from myrm_agent_harness.toolkits.browser.domain_filter import DomainAllowlist, install_domain_filter

            try:
                await install_domain_filter(
                    context,
                    domain_allowlist or DomainAllowlist.from_strings(()),
                    domain_blocklist=domain_blocklist,
                    resource_block=resource_block,
                    allow_private_networks=allow_private_networks,
                )
            except Exception:
                await context.close()
                raise

        return context

    def _build_context_options(
        self,
        context_type: str,
        emulation: EmulationConfig | None,
        extra_kwargs: dict[str, object] | None,
        context_key: str | None = None,
        *,
        extension_attached: bool = False,
    ) -> dict[str, object]:
        """Build context options based on type and configuration."""
        if extension_attached:
            ctx_opts = dict(_EXTENSION_CONTEXT_OPTIONS)
        else:
            ctx_opts = self._build_launched_context_options(context_type, emulation, context_key)

        if extra_kwargs:
            playwright_kwargs = {k: v for k, v in extra_kwargs.items() if k not in _POLICY_KWARGS}
            ctx_opts.update(playwright_kwargs)

        return ctx_opts

    def _build_launched_context_options(
        self,
        context_type: str,
        emulation: EmulationConfig | None,
        context_key: str | None,
    ) -> dict[str, object]:
        """Options of a context in a browser the pool owns or may fully control: identity, proxy and emulation included."""
        ctx_opts = dict(_STEALTH_CONTEXT_OPTIONS if context_type == _STEALTH_TYPE else _DEFAULT_CONTEXT_OPTIONS)
        # Always explicit: certificate checking is the operator's decision, not a property of the context kind.
        ctx_opts["ignore_https_errors"] = self._ignore_https_errors

        if self._proxy_pool:
            session_id = context_key or context_type
            proxy_config = self._proxy_pool.get_for_session(session_id)
            ctx_opts["proxy"] = proxy_config.to_playwright_dict()

        effective_emulation = emulation or self._default_emulation
        if effective_emulation:
            ctx_opts.update(effective_emulation.to_playwright_kwargs())
            if effective_emulation.locale:
                _sync_accept_language(ctx_opts, effective_emulation.locale)

        return ctx_opts

    @staticmethod
    async def _apply_stealth(context: BrowserContext) -> None:
        """Apply stealth anti-detection patches to a STEALTH context.

        Registers stealth.js as an init script, so the browser runs it in every document before the page's own scripts
        (popups that keep their opener are the exception: ``BROWSER_SYSTEM.md`` section 10). Covers 13 anti-detection
        vectors: navigator patches, toString disguise, anti-debugger neutralization, Performance API cleanup.
        """
        from .stealth import get_stealth_script

        await context.add_init_script(get_stealth_script())
