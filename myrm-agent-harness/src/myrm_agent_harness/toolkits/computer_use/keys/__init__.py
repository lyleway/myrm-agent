"""Key interpretation of the desktop vision tool: key text to one canonical combination, or a refusal with its remedy.

[INPUT]
- .admission::admit_key, KeyRefusal (POS: key text to a combination that may be sent, or the refusal with its audit decision)
- .interpreter::interpret_key (POS: key text to a canonical combination)
- .vocabulary::exit_names (POS: a canonical combination as the key names of one platform's input layer)
- .grammar::operator_rejection (POS: the platform-free refusal of a lone printable operator)
- .model::KeyCombo, KeyRejection, RejectionKind (POS: the canonical combination and the refusal)

[OUTPUT]
- admit_key, KeyRefusal, interpret_key, exit_names, operator_rejection, KeyCombo, KeyRejection, RejectionKind

[POS]
Facade of the keys package; the vocabulary, the grammar, the interpreter and the block list live in their own modules.
"""

from __future__ import annotations

from .admission import KeyRefusal, admit_key
from .grammar import operator_rejection
from .interpreter import interpret_key
from .model import KeyCombo, KeyRejection, RejectionKind
from .vocabulary import exit_names

__all__ = [
    "KeyCombo",
    "KeyRefusal",
    "KeyRejection",
    "RejectionKind",
    "admit_key",
    "exit_names",
    "interpret_key",
    "operator_rejection",
]
