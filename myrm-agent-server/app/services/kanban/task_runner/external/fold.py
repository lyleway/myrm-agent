"""What one delegated turn amounted to, folded from its frontend events as they stream.

[INPUT]
- app.services.external_agents.delegation::guidance_kind, roots_not_attached (POS: the kind of guidance an error event carries; the step saying the agent was not given the turn's extra folders)

[OUTPUT]
- TurnError: how a turn failed (the words to show, and the guidance kind when the user has steps to follow)
- TurnFold: the closing words, token usage, error and stop of a turn, whether the agent was given the task's further repositories, plus the line to show while it runs

[POS]
The task runner has no chat to render the turn into: it needs the answer the agent closed with, what the turn cost,
how it failed, and a line that says what the agent is doing now. The answer is the text after the agent's last tool call
(what it says before is narration of the work); a turn that used no tool is all answer.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from app.services.external_agents.delegation import guidance_kind, roots_not_attached

# The agent's tool lines come as "agent: Tool — what it does"; a progress note shows the start of one.
_NOTE_CHARS = 160
_PROGRESS_INTERVAL_SECONDS = 5.0
_USAGE_KEYS = ("input_tokens", "output_tokens", "total_tokens")


@dataclass(frozen=True, slots=True)
class TurnError:
    """A failed turn: ``kind`` is set when the user has steps to follow (not signed in, not installed, ...)."""

    message: str
    kind: str | None


class TurnFold:
    """Folds the events of one turn; ``add`` takes them in the order they stream."""

    def __init__(self) -> None:
        self._closing: list[str] = []
        self._text: list[str] = []
        self._usage = dict.fromkeys(_USAGE_KEYS, 0)
        self._note: str | None = None
        self._noted_at: float | None = None
        self.error: TurnError | None = None
        self.cancelled = False
        # The agent could not be given the extra folders it was offered, so it worked in the main folder alone.
        self.roots_withheld = False

    @property
    def summary(self) -> str:
        """The agent's closing words, or everything it said when it closed with none."""
        return ("".join(self._closing) or "".join(self._text)).strip()

    @property
    def usage(self) -> dict[str, int] | None:
        """The tokens the turn used, as the run record keeps them; ``None`` when the agent reported none."""
        return dict(self._usage) if self._usage["total_tokens"] else None

    def add(self, event: Mapping[str, object]) -> None:
        match event.get("type"):
            case "message":
                content = event.get("data")
                if isinstance(content, str):
                    self._closing.append(content)
                    self._text.append(content)
            case "tasks_steps":
                self.roots_withheld = self.roots_withheld or roots_not_attached(event)
                self._on_step(event)
            case "token_usage":
                self._on_usage(event.get("data"))
            case "error":
                data = event.get("data")
                self.error = TurnError(data if isinstance(data, str) and data else "Unknown error", guidance_kind(event))
            case "cancelled":
                self.cancelled = True

    def take_progress(self, now: float) -> str | None:
        """The tool line to show, once per interval and only when it is new; ``now`` is a monotonic clock reading."""
        if self._note is None or (self._noted_at is not None and now - self._noted_at < _PROGRESS_INTERVAL_SECONDS):
            return None
        note, self._note, self._noted_at = self._note, None, now
        return note

    def _on_step(self, event: Mapping[str, object]) -> None:
        # A tool call starting is a step without a state, and the words said so far were narration of the work.
        step_key = event.get("step_key")
        if not (isinstance(step_key, str) and step_key.endswith("_tool")) or event.get("status"):
            return
        self._closing.clear()
        items = event.get("data")
        line = items[0].get("text") if isinstance(items, list) and items and isinstance(items[0], dict) else None
        if isinstance(line, str) and line:
            self._note = line if len(line) <= _NOTE_CHARS else f"{line[: _NOTE_CHARS - 1]}…"

    def _on_usage(self, data: object) -> None:
        if not isinstance(data, dict):
            return
        for key in _USAGE_KEYS:
            value = data.get(key)
            if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                self._usage[key] += value
