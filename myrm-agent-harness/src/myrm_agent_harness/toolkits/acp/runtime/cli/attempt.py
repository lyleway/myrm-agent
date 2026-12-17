"""What a turn says to a CLI, what one process run of it turned out to be, and how the turn ends.

[INPUT]
- toolkits.acp.context_brief::HistoryProvider (POS: The earlier conversation a fresh agent session is given back; type-only)
- toolkits.acp.runtime.cli.failure::classify_failure (POS: Error vocabulary of CliRuntime)
- toolkits.acp.runtime.cli.turn_parser::CliResult (POS: Output parsing of CliRuntime)
- toolkits.acp.runtime.image_blocks::ImageBlock (POS: Image input shared by CliRuntime and AcpRuntime)
- toolkits.acp.types::AcpErrorCode, RuntimeEvent, RuntimeEventType, create_event (POS: ACP runtime type definitions layer. Provides all ACP-related core abstractions and data structures, serving as the foundation for the entire ACP module.)
- toolkits.acp.status_updates::StopReason (POS: ACP status_update vocabulary: the notices a turn reports to its host, and the factories that build them)

[OUTPUT]
- TurnInput: the prompt, images and history source of a turn, kept apart from the process runs that carry them out
- Attempt: the record of one process run, filled in while its events stream; ``is_stale_resume`` and ``closing_events`` read it

[POS]
Per-run bookkeeping of CliRuntime, apart from the decisions it takes (how a turn is launched, resumed, retried).
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from myrm_agent_harness.toolkits.acp.runtime.cli.failure import classify_failure
from myrm_agent_harness.toolkits.acp.runtime.cli.turn_parser import CliResult
from myrm_agent_harness.toolkits.acp.runtime.image_blocks import ImageBlock
from myrm_agent_harness.toolkits.acp.status_updates import StopReason
from myrm_agent_harness.toolkits.acp.types import AcpErrorCode, RuntimeEvent, RuntimeEventType, create_event

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.acp.context_brief import HistoryProvider

logger = logging.getLogger(__name__)

_ACTIVITY_EVENTS = frozenset(
    {
        RuntimeEventType.TEXT_DELTA,
        RuntimeEventType.REASONING_DELTA,
        RuntimeEventType.TOOL_START,
        RuntimeEventType.TOOL_RESULT,
    }
)


@dataclass(frozen=True, slots=True)
class TurnInput:
    """What a turn says: its prompt, its images and where the earlier messages come from (a run may start fresh)."""

    prompt: str
    blocks: Sequence[ImageBlock] = ()
    history: HistoryProvider | None = None


@dataclass(slots=True)
class Attempt:
    """What one process run turned out to be; filled in while its events stream."""

    announced: bool = False
    has_text: bool = False
    has_activity: bool = False
    error_streamed: bool = False
    returncode: int = 0
    killed: bool = False
    stderr: str = ""
    notice: str = ""
    # What the CLI said when this runtime ended the run for retrying a request the API answers 401 for.
    auth_rejection: str = ""
    result: CliResult | None = None

    def note(self, event: RuntimeEvent) -> None:
        if event.type in _ACTIVITY_EVENTS:
            self.has_activity = True
        if event.type is RuntimeEventType.TEXT_DELTA:
            self.has_text = True
        elif event.type is RuntimeEventType.ERROR:
            self.error_streamed = True

    @property
    def is_stale_resume(self) -> bool:
        """A resumed run the CLI itself rejected before it announced a session or did anything.

        That is the CLI saying it no longer knows the conversation (cleared or expired). A run this runtime
        stopped says nothing about the conversation, and one that announced a session knew it.
        """
        return not self.announced and self.returncode > 0 and not self.killed and not self.has_activity

    def closing_events(self, session_id: str, owner: str) -> list[RuntimeEvent]:
        """The events that end a turn: DONE, or the one ERROR that says why it failed; ``owner`` names the backend."""
        error = classify_failure(
            result=self.result,
            returncode=self.returncode,
            stderr=self.stderr,
            killed=self.killed,
            notice=self.notice,
            auth_rejection=self.auth_rejection,
        )
        hit_turn_limit = self.result is not None and self.result.hit_turn_limit
        stop_reason = StopReason.MAX_TURN_REQUESTS if hit_turn_limit else StopReason.END_TURN
        done = create_event(RuntimeEventType.DONE, session_id, stop_reason=stop_reason)
        if error is None:
            return [done]
        if error.code is AcpErrorCode.PROCESS_CRASHED:
            if self.error_streamed:
                return []
            if self.has_text:
                logger.warning(
                    "cli_process_exited_nonzero name=%s code=%d stderr=%s", owner, self.returncode, self.stderr[:200]
                )
                return [done]
        return [create_event(RuntimeEventType.ERROR, session_id, error=error)]
