"""Data model of the key interpretation layer: the canonical combination and the refusal that carries its remedy.

[INPUT]
- types::ModifierKey (POS: shared type definitions consumed by all computer_use submodules)

[OUTPUT]
- MODIFIER_ORDER: the fixed order modifiers are spelled and pressed in
- KeyCombo: a canonical key combination, the modifier set plus one main key
- RejectionKind, KeyRejection: why key text was refused, with the remedy the model is told

[POS]
Leaf of the keys package: it imports neither the vocabulary, the grammar nor the interpreter, so each of them can
return these types.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from myrm_agent_harness.toolkits.computer_use.types import ModifierKey

MODIFIER_ORDER: tuple[ModifierKey, ...] = ("meta", "ctrl", "alt", "shift")


@dataclass(frozen=True, slots=True)
class KeyCombo:
    """A canonical combination: pressing every modifier, then the one main key, then releasing in reverse.

    A chord of modifiers only (``alt+shift``) is spelled with its last modifier in `MODIFIER_ORDER` as the main key,
    so one physical chord has one spelling whatever order the model wrote it in.
    """

    modifiers: frozenset[ModifierKey]
    key: str

    @property
    def ordered_modifiers(self) -> tuple[ModifierKey, ...]:
        return tuple(modifier for modifier in MODIFIER_ORDER if modifier in self.modifiers)

    @property
    def spelling(self) -> str:
        return "+".join((*self.ordered_modifiers, self.key))


class RejectionKind(StrEnum):
    OPERATOR = "operator"  # a lone printable operator, which is a character to type and not a key
    SYSTEM_KEY = "system_key"  # a key that powers off, suspends, locks or logs out the machine
    INVALID = "invalid"  # outside the grammar or the vocabulary


@dataclass(frozen=True, slots=True)
class KeyRejection:
    """Key text that is not sent: what is wrong with it, and what to send instead."""

    kind: RejectionKind
    message: str
    remedy: str

    @classmethod
    def invalid(cls, message: str, remedy: str) -> KeyRejection:
        return cls(RejectionKind.INVALID, message, remedy)

    def reply(self) -> str:
        """The model-facing text: a refusal of the machine's safety, or an error in the call itself."""
        prefix = "Error" if self.kind is RejectionKind.INVALID else "Safety"
        return f"{prefix}: {self.message}\n[REMEDY_HINT: {self.remedy}]"
