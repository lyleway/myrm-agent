"""Typed host contract of the BrowserSession mixins.

[INPUT]
- session.tab_controller::TabController (POS: tab lifecycle management)
- navigation::Navigator (POS: throttled page navigation)
- session.snapshot_manager::SnapshotManager, SnapshotResult (POS: snapshot generation)
- session.interactor::Interactor, session.extractor::Extractor (POS: element interaction, content extraction)
- session.structured_extractor::StructuredExtractor, session.browser_session_extraction_mixin::ContentVault, langchain_core.language_models::BaseChatModel (POS: the structured extraction, the vault for oversized extracted text and the vision model the extraction mixin works with)
- session.console_logger / network (NetworkLogger, NetworkIntelligence) / dialog_manager / device_emulator / vision_verifier (POS: per-page components owned by the aggregate root)
- pool::GlobalBrowserPool, pool.extension_bridge::ExtensionBridge (POS: browser pool, user-browser extension bridge)
- observability::BrowserObservability, recording_manager::RecordingManager, session.download::DownloadManager, session.session_persistence::SessionPersistence (POS: optional per-session services owned by the aggregate root)
- captcha::CaptchaCoordinator, captcha.protocols::CaptchaHandleResult (POS: CAPTCHA detection and solving coordination, the structured result of one detection)
- snapshot::RefInfo (POS: element reference metadata)
- utils.runtime.user_control::UserControl, DEFAULT_WAIT_TIMEOUT_S (POS: control hold and wait budget the mixins' takeover wait is typed against)

[OUTPUT]
- SessionHost: base of the interaction, download, navigation, tab, page, CAPTCHA, network, lifecycle, takeover and
  extraction mixins; declares the attributes and methods the BrowserSession aggregate root and its mixins provide to one
  another. Type-checking only: at runtime it is `object`, so the MRO of BrowserSession is unchanged.

[POS]
Single typed declaration of what a session mixin may rely on from its host, so a mixin does not
repeat attribute stubs and a signature drift in the aggregate root fails type checking instead of
failing at runtime.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from langchain_core.language_models import BaseChatModel
    from patchright.async_api import Page

    from myrm_agent_harness.utils.runtime.user_control import DEFAULT_WAIT_TIMEOUT_S, UserControl

    from ..captcha import CaptchaCoordinator
    from ..captcha.protocols import CaptchaHandleResult
    from ..navigation import Navigator
    from ..observability import BrowserObservability
    from ..pool import GlobalBrowserPool
    from ..pool.config import BrowserEngine, LaunchMode
    from ..pool.extension_bridge import ExtensionBridge
    from ..recording_manager import RecordingManager
    from ..snapshot import RefInfo
    from .browser_session_extraction_mixin import ContentVault
    from .console_logger import ConsoleLogger
    from .device_emulator import DeviceEmulator
    from .dialog_manager import DialogManager
    from .download import DownloadManager
    from .extractor import Extractor
    from .interactor import Interactor
    from .network import NetworkIntelligence, NetworkLogger
    from .session_persistence import SessionPersistence
    from .snapshot_manager import SnapshotManager, SnapshotResult
    from .structured_extractor import StructuredExtractor
    from .tab_controller import TabController
    from .vision_verifier import VisionVerifier

    class SessionHost:
        _browser_pool: GlobalBrowserPool
        _extension_bridge: ExtensionBridge | None
        _allow_private_networks: bool
        _context_key: str | None
        _observability: BrowserObservability | None
        _auto_restore_domains: list[str]
        _auto_restored: bool
        _engine_preference: BrowserEngine | None
        _launch_mode_preference: LaunchMode | None
        user_control: UserControl
        observed_generation: int
        _terminal_challenges: dict[str, float]
        _captcha_coordinator: CaptchaCoordinator | None
        _vision_verifier: VisionVerifier
        _tab_controller: TabController
        _device_emulator: DeviceEmulator
        _network_logger: NetworkLogger
        _console_logger: ConsoleLogger
        _network_intelligence: NetworkIntelligence
        _dialog_manager: DialogManager
        _persistence: SessionPersistence | None
        _recording_manager: RecordingManager | None
        _download_manager: DownloadManager | None
        _seen_vault_domains: set[str]
        _navigator: Navigator | None
        _snapshot_manager: SnapshotManager | None
        _interactor: Interactor | None
        _extractor: Extractor | None
        _structured_extractor: StructuredExtractor
        _content_vault: ContentVault | None
        _vision_llm: BaseChatModel | None
        _hitl_caller_tool: str | None

        async def _initialize_components(self) -> None: ...
        async def _ensure_components(self) -> None: ...
        async def _note_vault_session(self, domain: str) -> None: ...
        async def _ensure_not_user_takeover(self, timeout: float = DEFAULT_WAIT_TIMEOUT_S) -> None: ...
        async def _publish_inspector_view(
            self, *, snapshot_result: SnapshotResult | None = None, force: bool = False
        ) -> None: ...
        def _require_navigator(self) -> Navigator: ...
        def _require_snapshot_manager(self) -> SnapshotManager: ...
        def _require_interactor(self) -> Interactor: ...
        def _require_extractor(self) -> Extractor: ...
        def get_active_page(self) -> Page: ...
        def get_active_tab_id(self) -> str: ...
        def get_ref_info(self, ref_id: str) -> RefInfo | None: ...
        async def _handle_captcha_if_detected(self) -> CaptchaHandleResult | None: ...
        def _assert_not_blocklisted(self, url: str) -> None: ...
        def is_browser_managed(self) -> bool: ...
        async def navigate(self, url: str, verify_goal: str | None = None) -> str: ...
        async def new_tab(self, url: str | None = None) -> str: ...
        async def restart(self, engine: str | None = None, restore_url: bool = True) -> str: ...
        async def notify_progress(self, message: str) -> None: ...
        async def snapshot(
            self,
            *,
            scope: str = "content",
            compact: bool = False,
            max_tokens: int = 0,
            diff: bool = True,
            update_baseline: bool = True,
        ) -> SnapshotResult: ...
else:
    SessionHost = object
