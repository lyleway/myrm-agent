"""Browser observability — recording and progress tracking.

Provides minimal observability for browser automation:
- Video recording (development mode or on-demand)
- Progress notifications
- Final screenshot capture


[INPUT]
- (none)

[OUTPUT]
- RecordingConfig: Recording configuration (enabled, output_dir, retention_policy)
- ProgressCallback: Type alias for progress notification callback
- BrowserObservability: Manages recording lifecycle and progress tracking

[POS]
Observability module for the browser toolkit. Provides video recording and progress notifications
for debugging and UX optimization. Follows a minimalist principle: records only in dev environment or on failure by default, avoiding over-engineering.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[str], Awaitable[None]]


@dataclass(frozen=True)
class RecordingConfig:
    """Recording configuration for browser sessions.

    Attributes:
        enabled: Whether recording is enabled
        output_dir: Directory to save recordings (relative or absolute)
        save_on_success: Whether to keep recordings of successful tasks
        save_on_failure: Whether to keep recordings of failed tasks
        video_size: Video dimensions (width, height)
    """

    enabled: bool = False
    output_dir: str = "./videos"
    save_on_success: bool = False
    save_on_failure: bool = True
    video_size: tuple[int, int] = (1280, 720)


class BrowserObservability:
    """Browser observability manager.

    Manages recording lifecycle and progress notifications.
    Minimal implementation following the principle of progressive enhancement.
    """

    def __init__(
        self,
        recording_config: RecordingConfig,
        progress_callback: ProgressCallback | None = None,
    ) -> None:
        """Initialize observability manager.

        Args:
            recording_config: Recording configuration
            progress_callback: Optional callback for progress notifications
        """
        self._config = recording_config
        self._progress_callback = progress_callback
        self._video_path: Path | None = None
        self._task_succeeded: bool = True

    @property
    def recording_enabled(self) -> bool:
        """Whether recording is currently enabled."""
        return self._config.enabled

    @property
    def video_path(self) -> Path | None:
        """Path to the recorded video file (if recording was enabled)."""
        return self._video_path

    def get_context_kwargs(self) -> dict[str, object]:
        """Get BrowserContext initialization kwargs for recording.

        Returns:
            Dictionary of kwargs to pass to browser.new_context()
        """
        if not self._config.enabled:
            return {}

        # Ensure output directory exists
        output_dir = Path(self._config.output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)

        return {
            "record_video_dir": str(output_dir),
            "record_video_size": {
                "width": self._config.video_size[0],
                "height": self._config.video_size[1],
            },
        }

    async def notify_progress(self, message: str) -> None:
        """Send progress notification to user.

        Args:
            message: Progress message (e.g., "Step 2/5: filling in the form")
        """
        if self._progress_callback:
            try:
                await self._progress_callback(message)
            except Exception as e:
                logger.warning("Progress callback failed: %s", e)

    def mark_task_status(self, success: bool) -> None:
        """Mark the task execution status.

        Args:
            success: Whether the task succeeded
        """
        self._task_succeeded = success

    def cleanup_recording(self, video_path: Path | None = None, discarded: Sequence[Path] = ()) -> None:
        """Keep or delete the recording of this session, according to the task status, and delete the other videos.

        Args:
            video_path: The video of the page the session reports. None when that page has no video: nothing is kept or
                deleted, because another session's video may sit in the same output directory.
            discarded: The videos of the session's other pages. They are never reported, so they are deleted.

        Should be called after the browser context is closed (when the video files are written).
        """
        if not self._config.enabled:
            return

        for path in discarded:
            try:
                path.unlink(missing_ok=True)
                logger.info("Recording deleted (not reported): %s", path)
            except OSError as e:
                logger.warning("Failed to delete recording %s: %s", path, e)

        if video_path is None:
            logger.warning("Recording was enabled but the page has no video path; no recording was kept or deleted")
            return

        self._video_path = video_path

        # Decision logic: keep or delete based on task status
        should_keep = (self._task_succeeded and self._config.save_on_success) or (
            not self._task_succeeded and self._config.save_on_failure
        )

        if should_keep:
            logger.info("Recording saved: %s (task_success=%s)", self._video_path, self._task_succeeded)
        else:
            try:
                self._video_path.unlink()
                logger.info("Recording deleted: %s (task_success=%s)", self._video_path, self._task_succeeded)
                self._video_path = None
            except Exception as e:
                logger.warning("Failed to delete recording %s: %s", self._video_path, e)
