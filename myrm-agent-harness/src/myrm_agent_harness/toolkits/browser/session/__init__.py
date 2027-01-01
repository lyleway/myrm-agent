"""Browser session components.

Single-responsibility components following SOLID principles. Navigator lives in
``toolkits/browser/navigation``, used by BrowserSession.
"""

from .browser_session import BrowserSession
from .browser_session_extraction_mixin import ContentVault
from .dialog_manager import DialogManager, DialogPolicy
from .download import DownloadConfig, DownloadError, DownloadManager, DownloadResult
from .extractor import Extractor
from .interactor import Interactor
from .snapshot_manager import SnapshotManager
from .structured_extractor import StructuredExtractor
from .tab_controller import TabController

__all__ = [
    "BrowserSession",
    "ContentVault",
    "DialogManager",
    "DialogPolicy",
    "DownloadConfig",
    "DownloadError",
    "DownloadManager",
    "DownloadResult",
    "Extractor",
    "Interactor",
    "SnapshotManager",
    "StructuredExtractor",
    "TabController",
]
