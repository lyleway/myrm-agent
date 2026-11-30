"""Browser session — aggregation root with SOLID principles.


[INPUT]
- pool.browser_pool::GlobalBrowserPool (POS: global browser pool)
- session.tab_controller::TabController (POS: tab lifecycle management)
- navigation::Navigator (POS: page navigation with throttling)
- session.snapshot_manager::SnapshotManager (POS: snapshot generation)
- session.interactor::Interactor (POS: element interaction + ref failure diagnosis and monitoring)
- session.extractor::Extractor (POS: content extraction)
- session.structured_extractor::StructuredExtractor (POS: LLM-based structured data extraction using JSON Schema)
- session.vision_verifier::VisionVerifier (POS: 3-layer visual action verification)
- session.network::NetworkLogger (POS: network request log capture)
- session.network::NetworkIntelligence (POS: CDP-based API request outcomes and lazy response bodies)
- session_vault::SessionVault (POS: AES-256-GCM encrypted session storage)
- snapshot::RefInfo (POS: element reference metadata)
- utils.runtime.user_control::UserControl, get_user_control (POS: process-wide human-control hold the session consults)
- domain_filter::DomainAllowlist (POS: domain filter allowlist)
- observability::BrowserObservability (POS: recording and profiling)
- session.browser_session_extraction_mixin::BrowserSessionExtractionMixin (POS: content extraction and screenshot compare APIs)
- session.browser_session_page_mixin::BrowserSessionPageMixin (POS: viewport/dialog/JS and other page-level APIs)
- session.browser_session_interaction_mixin::BrowserSessionInteractionMixin (POS: ref-based and coordinate-based interaction APIs)
- session.browser_session_download_mixin::BrowserSessionDownloadMixin (POS: file download APIs)
- session.browser_session_persistence_mixin::BrowserSessionPersistenceMixin (POS: SessionVault persistence API)
- session.browser_session_recording_mixin::BrowserSessionRecordingMixin (POS: trace/HAR recording API)
- session.takeover::BrowserSessionTakeoverMixin (POS: the wait before every call that acts on the page; stops a script planned before a hand-back)
- session.browser_session_navigation_mixin::BrowserSessionNavigationMixin (POS: navigation, tab switching, CAPTCHA)
- session.browser_session_lifecycle_mixin::BrowserSessionLifecycleMixin (POS: restart/close and component init)
- session.browser_session_view_mixin::BrowserSessionViewMixin (POS: Browser Live Co-View SSE mixin)
- session.browser_session_network_mixin::BrowserSessionNetworkMixin (POS: console and network log APIs)
- session.download::DownloadManager (POS: file download management; judges every download before keeping it)
- session.download::DownloadConfig (POS: where a download manager keeps files, how much, for how long, and which kinds)
- session.dialog_manager::DialogManager, DialogPolicy (POS: JS dialog lifecycle management)

[OUTPUT]
- BrowserSession: browser session manager (aggregate root)
  - snapshot(...) -> SnapshotResult: generate ARIA snapshot (frozen dataclass, immutable)
  - interact(action, ref, text, verify_goal) -> str: ref-based element interaction
  - interact_at(action, x, y, text, target_x, target_y, verify_goal) -> str: coordinate-based interaction for canvas/rich-editor pages
  - extract_text(...) -> str: extract page text with pagination support
  - extract_structured(...) -> str: extract structured JSON data via LLM + JSON Schema
  - extract_media(...) -> str: extract high-value media resource URLs (images/videos/audio)
  - get_ref_info(ref_id: str) -> RefInfo | None: get element reference info
  - get_all_refs() -> MappingProxyType[str, RefInfo]: get all element reference mappings (immutable view)
  - get_active_page() -> Page: return the active page (public facade over the tab controller)
  - user_control / observed_generation: the process-wide control hold, and the hand-over the model last looked at the page after (the tool gate advances it)
  - get_session_hash(domain: str) -> str | None: get cached session state hash (in-memory read)
  - stats: dict[str, object]: statistics info (includes ref_failures monitoring metrics)
  - notify_progress(message) -> None: push to observability hook and agent SSE via progress_sink
  - is_browser_managed() -> bool: True when active page is sandbox-launched (VNC path)

[POS]
Browser session manager. As the aggregate root, composes single-responsibility components:
1. TabController (tab management)
2. Navigator (navigation with throttling)
3. SnapshotManager (snapshots)
4. Interactor (interaction + failure diagnosis and monitoring)
5. Extractor (raw content extraction)
6. StructuredExtractor (LLM-based structured data extraction, optional)
7. VisionVerifier (visual action verification, optional)
8. NetworkLogger (network request logging)
9. NetworkIntelligence (CDP-based API request outcomes and lazy response bodies)
10. SessionVault (encrypted session storage, optional)
11. DownloadManager (file download management, optional; every download is judged with the navigator's address policy;
    without a ``download_config`` the session has none and its browser context accepts no download)
12. CaptchaCoordinator (CAPTCHA detection and solving coordination, optional)
13. DialogManager (JS dialog lifecycle handling with configurable policy)
14. ConsentDismisser (cookie consent auto-accept after navigation, zero LLM cost)

The aggregate root class combines mixins via multiple inheritance (View, Persistence, Recording, Takeover,
Extraction, Page, Interaction, Download, Network, Navigation, Lifecycle). MRO order is fixed: Network before
Navigation before Lifecycle so navigate() can call _initialize_components and restart().
"""

from __future__ import annotations

import logging
from types import MappingProxyType
from typing import TYPE_CHECKING

from myrm_agent_harness.toolkits.browser.observability import BrowserObservability
from myrm_agent_harness.toolkits.browser.recording_manager import RecordingManager
from myrm_agent_harness.toolkits.browser.utils.selectors import PASSWORD_FIELD_SELECTOR
from myrm_agent_harness.utils.runtime.user_control import UserControl, get_user_control

from ..navigation import Navigator
from .browser_session_download_mixin import BrowserSessionDownloadMixin
from .browser_session_extraction_mixin import BrowserSessionExtractionMixin, ContentVault
from .browser_session_interaction_mixin import BrowserSessionInteractionMixin
from .browser_session_lifecycle_mixin import BrowserSessionLifecycleMixin
from .browser_session_navigation_mixin import BrowserSessionNavigationMixin
from .browser_session_network_mixin import BrowserSessionNetworkMixin
from .browser_session_page_mixin import BrowserSessionPageMixin
from .browser_session_persistence_mixin import BrowserSessionPersistenceMixin
from .browser_session_recording_mixin import BrowserSessionRecordingMixin
from .browser_session_view_mixin import BrowserSessionViewMixin
from .console_logger import ConsoleLogger
from .device_emulator import DeviceEmulator
from .dialog_manager import DialogManager, DialogPolicy
from .download import DownloadConfig, DownloadManager
from .extractor import Extractor
from .interactor import Interactor
from .network import NetworkIntelligence, NetworkLogger
from .page_analyzer import PageAnalyzer
from .session_persistence import SessionPersistence
from .snapshot_manager import SnapshotManager, SnapshotResult
from .structured_extractor import StructuredExtractor
from .tab_controller import TabController
from .takeover import BrowserSessionTakeoverMixin
from .vision_verifier import VisionVerifier
from .web_vitals import WebVitalsCollector

if TYPE_CHECKING:
    from langchain_core.language_models import BaseChatModel

    from myrm_agent_harness.toolkits.browser.captcha.protocols import CaptchaSolver
    from myrm_agent_harness.toolkits.browser.domain_filter import DomainAllowlist
    from myrm_agent_harness.toolkits.browser.pool import ContextType, GlobalBrowserPool
    from myrm_agent_harness.toolkits.browser.pool.extension_bridge import ExtensionBridge
    from myrm_agent_harness.toolkits.browser.session_vault import SessionVault
    from myrm_agent_harness.toolkits.browser.snapshot import RefInfo

logger = logging.getLogger(__name__)


class BrowserSession(
    BrowserSessionViewMixin,
    BrowserSessionPersistenceMixin,
    BrowserSessionRecordingMixin,
    BrowserSessionTakeoverMixin,
    BrowserSessionExtractionMixin,
    BrowserSessionPageMixin,
    BrowserSessionInteractionMixin,
    BrowserSessionDownloadMixin,
    BrowserSessionNetworkMixin,
    BrowserSessionNavigationMixin,
    BrowserSessionLifecycleMixin,
):
    """Browser session manager (aggregate root)

    Composes TabController, Navigator, SnapshotManager, Interactor, Extractor, NetworkLogger,
    SessionPersistence, and optional CAPTCHA/download subsystems via mixins.
    """

    def __init__(
        self,
        browser_pool: GlobalBrowserPool,
        context_type: ContextType,
        context_key: str | None = None,
        session_vault: SessionVault | None = None,
        observability: BrowserObservability | None = None,
        debug_mode: bool = False,
        domain_allowlist: DomainAllowlist | None = None,
        domain_blocklist: DomainAllowlist | None = None,
        download_config: DownloadConfig | None = None,
        auto_restore_domains: list[str] | None = None,
        captcha_solver: CaptchaSolver | None = None,
        content_vault: ContentVault | None = None,
        vision_llm: BaseChatModel | None = None,
        extension_bridge: ExtensionBridge | None = None,
        *,
        allow_private_networks: bool = False,
        engine_preference: str | None = None,
        launch_mode_preference: str | None = None,
        dialog_policy: str | None = None,
        auto_dismiss_consent: bool = True,
    ):
        """Initialize BrowserSession.

        Args:
            browser_pool: Global browser pool
            context_type: Context purpose classification
            context_key: Context identifier
            session_vault: Session vault for persistence
            observability: Observability configuration
            debug_mode: Enable debug mode
            domain_allowlist: Domain allowlist
            domain_blocklist: Domain blocklist (blocked domains)
            download_config: Turns download support on (without one the session keeps no download); sets where files go and the limits
            auto_restore_domains: Domains to auto-restore session for
            captcha_solver: CAPTCHA solver
            content_vault: Content vault for long extracted text and long response bodies
            vision_llm: Vision LLM for visual tasks
            extension_bridge: Extension bridge for private URL fallback in sandbox mode
            allow_private_networks: Allow loopback/private-network targets (navigation and the context's request filter)
            engine_preference: Preferred browser engine (e.g. 'chromium_patchright', 'firefox_camoufox').
            launch_mode_preference: Per-agent launch mode override (e.g. 'extension' to use user's real browser).
            dialog_policy: Dialog handling strategy ('smart', 'auto_accept', 'auto_dismiss', 'wait_for_agent').
            auto_dismiss_consent: Auto-accept cookie consent banners after navigation (default True).
        """
        from myrm_agent_harness.toolkits.browser.pool.config import BrowserEngine, LaunchMode

        try:
            self._engine_preference = BrowserEngine(engine_preference) if engine_preference else None
        except ValueError:
            logger.warning(f"Invalid engine preference '{engine_preference}', falling back to pool default.")
            self._engine_preference = None

        try:
            self._launch_mode_preference = LaunchMode(launch_mode_preference) if launch_mode_preference else None
        except ValueError:
            logger.warning(f"Invalid launch_mode preference '{launch_mode_preference}', falling back to pool default.")
            self._launch_mode_preference = None

        self._browser_pool = browser_pool
        self._context_type = context_type
        self._context_key = context_key
        self._observability = observability
        self._debug_mode = debug_mode
        self._allow_private_networks = allow_private_networks
        self._extension_bridge = extension_bridge
        self._auto_restore_domains = auto_restore_domains or []
        self._auto_restored = False
        self._domain_blocklist = domain_blocklist

        context_kwargs: dict[str, object] = dict(observability.get_context_kwargs()) if observability else {}
        policy_kwargs = {  # consumed by ContextFactory; only the active entries are passed on
            "domain_allowlist": domain_allowlist,
            "domain_blocklist": domain_blocklist,
            "allow_private_networks": allow_private_networks,
        }
        context_kwargs.update({key: value for key, value in policy_kwargs.items() if value})
        # Without a download manager nothing judges a download, so the browser must keep none: by default it
        # saves every one a page starts to disk and holds it until the context closes.
        context_kwargs["accept_downloads"] = download_config is not None
        self._device_emulator = DeviceEmulator()
        self._tab_controller = TabController(
            browser_pool,
            context_type,
            context_kwargs,
            # Clear per-page device emulation when a tab leaves the session
            # through any path (close/evict/popup-close), not just explicit
            # close_tab, so pool-recycled pages never keep mobile overrides.
            on_tab_closed=self._device_emulator.forget_page,
            # Popups (target=_blank/OAuth) also inherit the active device so
            # tab-level emulation stays consistent across every creation path.
            on_tab_created=self._device_emulator.reapply,
        )
        self._navigator: Navigator | None = None
        self._snapshot_manager: SnapshotManager | None = None
        self._interactor: Interactor | None = None
        self._extractor: Extractor | None = None
        self._network_logger = NetworkLogger()
        self._network_intelligence = NetworkIntelligence(content_vault=content_vault)
        self._web_vitals = WebVitalsCollector()
        self._console_logger = ConsoleLogger()
        self._persistence: SessionPersistence | None = SessionPersistence(session_vault) if session_vault else None
        self._recording_manager: RecordingManager | None = None
        self._download_manager: DownloadManager | None = (
            DownloadManager(download_config, verify_final_url=self._assert_download_final_url_allowed)
            if download_config is not None
            else None
        )
        self._session_hash_cache: dict[str, str] = {}
        self._hitl_caller_tool: str | None = None
        self._content_vault = content_vault
        self._vision_verifier = VisionVerifier(vision_llm)
        self._structured_extractor = StructuredExtractor(vision_llm)
        self._vision_llm = vision_llm

        self._session_lifecycle_hook = None

        # CAPTCHA coordination (optional — only active when a solver is provided)
        if captcha_solver is not None:
            from myrm_agent_harness.toolkits.browser.captcha import CaptchaCoordinator

            self._captcha_coordinator: CaptchaCoordinator | None = CaptchaCoordinator(captcha_solver)
        else:
            self._captcha_coordinator = None

        # Terminal challenge memory: domain → monotonic timestamp.
        # After CAPTCHA+CAMOUFOX both fail, the domain is recorded here.
        # Subsequent navigations to the same domain skip the 240s timeout
        # and return ToolError immediately (fast-fail). TTL: 10 minutes.
        self._terminal_challenges: dict[str, float] = {}

        # Dialog handling (always active — default SMART policy)
        try:
            policy = DialogPolicy(dialog_policy) if dialog_policy else DialogPolicy.SMART
        except ValueError:
            logger.warning(f"Invalid dialog_policy '{dialog_policy}', falling back to SMART.")
            policy = DialogPolicy.SMART
        self._dialog_manager = DialogManager(policy=policy)

        # Cookie consent auto-dismisser (active by default)
        from myrm_agent_harness.toolkits.browser.session.consent_dismisser import ConsentDismisser

        self._consent_dismisser = ConsentDismisser(enabled=auto_dismiss_consent)
        self._view_emit_last_monotonic = 0.0

        # Whether a person drives the browser is a process-wide fact; the session only consults it.
        # `observed_generation` is the control hand-over the model last looked at the page after.
        self.user_control: UserControl = get_user_control()
        self.observed_generation: int = self.user_control.generation

    async def snapshot(
        self,
        scope: str = "content",
        compact: bool = False,
        selector: str = "",
        max_tokens: int = 0,
        diff: bool = True,
        include_iframes: bool = True,
        max_depth: int | None = None,
        include_bbox: bool = False,
        *,
        publish_inspector_view: bool = True,
        update_baseline: bool = True,
    ) -> SnapshotResult:
        """Generate ARIA snapshot (with iframe traversal)"""
        await self._ensure_components()
        snapshot_manager = self._require_snapshot_manager()
        interactor = self._require_interactor()

        if self._debug_mode:
            include_bbox = True
        if self.observed_generation != self.user_control.generation:
            # A person used the page since the model last looked: a diff against the old tree would hide what they changed.
            diff = False

        result: SnapshotResult = await snapshot_manager.get_snapshot(
            scope=scope,
            compact=compact,
            selector=selector,
            max_tokens=max_tokens,
            diff=diff,
            include_iframes=include_iframes,
            max_depth=max_depth,
            include_bbox=include_bbox,
            update_baseline=update_baseline,
        )

        page = self._tab_controller.get_active_page()
        tab_id = self._tab_controller.get_active_tab_id()
        current_url = page.url

        self._tab_controller.update_snapshot_url(tab_id, current_url)
        interactor.refs.merge(
            result.refs,
            blocked=result.blocked,
            document=result.document,
            reach=result.reach,
            url=current_url,
        )

        if publish_inspector_view:
            await self._publish_inspector_view(snapshot_result=result)
        return result

    async def inspect(self) -> str:
        """Quick page structure analysis (metadata, smaller output than full snapshot)"""
        await self._ensure_components()

        page = self._tab_controller.get_active_page()
        analyzer = PageAnalyzer(page)
        structure = await analyzer.analyze()
        return analyzer.format_report(structure)

    def get_ref_info(self, ref_id: str) -> RefInfo | None:
        """Get RefInfo for a given ref_id."""
        if self._interactor is None:
            return None
        return self._interactor.refs.get(ref_id)

    def get_all_refs(self) -> MappingProxyType[str, RefInfo]:
        """Get the RefInfo of every ref the snapshots of the current document handed out."""
        if self._interactor is None:
            return MappingProxyType({})
        return self._interactor.refs.view()

    def get_session_hash(self, domain: str) -> str | None:
        """Get cached session hash for a domain.

        Args:
            domain: Session domain

        Returns:
            SHA-256 hash of session state, or None if not cached
        """
        return self._session_hash_cache.get(domain)

    async def notify_progress(self, message: str) -> None:
        """Send progress notification to observability hook and agent SSE stream."""
        if self._observability:
            await self._observability.notify_progress(message)

        from myrm_agent_harness.utils.runtime.progress_sink import get_tool_progress_sink

        sink = get_tool_progress_sink()
        if sink is not None:
            await sink.emit(
                {
                    "type": "status",
                    "step_key": "workflow_stage",
                    "status": "in_progress",
                    "data": {
                        "message": message,
                        "notify_progress": -1,
                        "notify_step_index": 0,
                        "notify_total_steps": 0,
                        "notify_category": "browser",
                        "notify_level": "info",
                    },
                }
            )

    async def get_web_vitals(self) -> str:
        """Collect and grade Core Web Vitals for the current page.

        Returns:
            Formatted report (metrics, slow resources, suggestions). Degrades
            gracefully when the page is not measurable yet.
        """
        await self._ensure_components()
        page = self._tab_controller.get_active_page()
        url = page.url
        report = await self._web_vitals.collect(page, url)
        return report.to_text()

    async def get_final_screenshot(self) -> bytes:
        """GetfinalStateScreenshot"""
        await self._ensure_components()

        if not self._tab_controller.list_tabs():
            raise RuntimeError("Cannot capture screenshot: no active tabs")

        page = self._tab_controller.get_active_page()
        # Redact password fields in screenshot to prevent privacy leaks
        password_locator = page.locator(PASSWORD_FIELD_SELECTOR)
        return await page.screenshot(type="png", full_page=False, mask=[password_locator])

    def mark_task_success(self) -> None:
        """Mark the task as succeeded."""
        if self._observability:
            self._observability.mark_task_status(success=True)

    def mark_task_failure(self) -> None:
        """Mark the task as failed."""
        if self._observability:
            self._observability.mark_task_status(success=False)

    def is_browser_managed(self) -> bool:
        """True when the active page runs in a sandbox-launched browser (managed/VNC path)."""
        try:
            if not self._tab_controller.list_tabs():
                return True
            page = self._tab_controller.get_active_page()
        except Exception:
            return True
        return self._browser_pool.is_managed_for_page(page)

    @property
    def stats(self) -> dict[str, object]:
        """Get statistics information.

        Returns:
            Statistics information Dict, Contains:
            - tab_controller: Tab Management Statistics
            - snapshot_manager: SnapshotStatistics (If already Initialize)
            - ref_failures: Ref Failure Metrics (If already Initialize)
                - total_failures: Total failures
                - total_interactions: Total interactions
                - failure_rate: Global failure rate (0.0-1.0)
                - recent_failure_rate: Recent 100 interactions failure rate (0.0-1.0)
                - top_failed_refs: Top failed refs (descending, max 10)
                - top_failed_actions: Top failed actions (descending)
            - recording: Recording State (If already Initialize)
        """
        stats: dict[str, object] = {"tab_controller": self._tab_controller.stats}

        if self._snapshot_manager:
            stats["snapshot_manager"] = self._snapshot_manager.stats

        if self._interactor:
            stats["ref_failures"] = self._interactor.metrics.to_dict()

        if self._recording_manager:
            stats["recording"] = self._recording_manager.get_status()

        if self._download_manager:
            stats["downloads"] = len(self._download_manager.downloads)

        return stats
