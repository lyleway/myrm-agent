"""[INPUT]
- none (imports no other project module)

[OUTPUT]
- ContextReferenceWarning: a notice about the @ references of one turn, as a code plus the numbers behind it
- ContextReferenceWarningCode: the codes the client words in the user's language

[POS]
The wire shape of the `context_reference_warning` stream event. The server states what happened and the client says it
in the user's language (`chat.fileMention.warning.*`), so no sentence is built here.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

ContextReferenceWarningCode = Literal[
    # More references than one message reads: params `limit`, `total`, `skipped`.
    "reference_limit",
    # File and workspace references of a chat that has no workspace were skipped: no params.
    "workspace_unavailable",
    # The expanded references take more than `percent` of the model's context window: params `tokens`, `limit`, `percent`.
    "injection_over_budget",
]


@dataclass(frozen=True, slots=True)
class ContextReferenceWarning:
    code: ContextReferenceWarningCode
    params: Mapping[str, int] = field(default_factory=dict)

    def to_stream_event(self, message_id: str) -> dict[str, object]:
        """The stream event of this warning for the assistant message of the turn."""
        return {
            "type": "context_reference_warning",
            "messageId": message_id,
            "data": {"code": self.code, "params": dict(self.params)},
        }
