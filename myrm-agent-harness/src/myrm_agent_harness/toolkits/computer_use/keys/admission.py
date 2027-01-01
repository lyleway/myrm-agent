"""Admission of the vision key action: key text in, a combination that may be sent or the refusal to give back.

[INPUT]
- keys.interpreter::interpret_key (POS: key text to a canonical combination or a refusal that carries its remedy)
- keys.blocking::blocked_combination (POS: the per-platform block list, matched by containment)
- keys.model::KeyCombo, KeyRejection, RejectionKind (POS: the canonical combination and the interpreter's refusal)
- code_execution.platform::OSType (POS: host OS names; type only)

[OUTPUT]
- admit_key: key text and platform -> KeyCombo or KeyRefusal
- KeyRefusal: the reply for the model, with the audit decision and a reason that holds none of the key text
- KeyDecision: the audit decision names a key refusal can carry

[POS]
The one decision point of the key action. `KeyRejection` is what the interpreter found wrong with the text; a
`KeyRefusal` is what the entry does about any refusal, the interpreter's or the block list's, so the reply the model
reads and the audit record always come from the same finding. A combination on the block list or a system action key
is a block of the machine's safety (`DESKTOP_KEY_BLOCKED`, which also counts as a policy denial); text that is no key
at all is a malformed call (`DESKTOP_KEY_REJECTED`). The reason names the class of refusal and, for the block list,
the table entry: never the key text, which can be anything the model wrote.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from myrm_agent_harness.toolkits.computer_use.keys.blocking import blocked_combination
from myrm_agent_harness.toolkits.computer_use.keys.interpreter import interpret_key
from myrm_agent_harness.toolkits.computer_use.keys.model import KeyCombo, KeyRejection, RejectionKind

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.code_execution.platform import OSType

KeyDecision = Literal["DESKTOP_KEY_BLOCKED", "DESKTOP_KEY_REJECTED"]

_REJECTION_AUDIT: dict[RejectionKind, tuple[KeyDecision, str]] = {
    RejectionKind.SYSTEM_KEY: ("DESKTOP_KEY_BLOCKED", "System action key"),
    RejectionKind.OPERATOR: ("DESKTOP_KEY_REJECTED", "Lone printable operator as key text"),
    RejectionKind.INVALID: ("DESKTOP_KEY_REJECTED", "Key text outside the key grammar or vocabulary"),
}


@dataclass(frozen=True, slots=True)
class KeyRefusal:
    """Key text that is not sent: the reply the model reads, and the decision to audit with a reason free of the text."""

    reply: str
    decision: KeyDecision
    reason: str


def admit_key(text: str, platform: OSType) -> KeyCombo | KeyRefusal:
    interpreted = interpret_key(text, platform)
    if isinstance(interpreted, KeyRejection):
        decision, reason = _REJECTION_AUDIT[interpreted.kind]
        return KeyRefusal(interpreted.reply(), decision, reason)
    if (entry := blocked_combination(interpreted, platform)) is not None:
        return KeyRefusal(
            f"Safety: Blocked dangerous key combination: {interpreted.spelling}",
            "DESKTOP_KEY_BLOCKED",
            f"Key combination on the block list: {entry.spelling}",
        )
    return interpreted
