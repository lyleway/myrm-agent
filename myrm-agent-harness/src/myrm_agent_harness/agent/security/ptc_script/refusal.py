"""What the model is told when the host could not read the script that calls a payment tool

[INPUT]
- vocabulary::MODULE_ATTRIBUTES (POS: The standard-library modules a pure script may import)

[OUTPUT]
- UNREADABLE_SCRIPT_REFUSAL: The fixed English refusal of a payment-like call from a script that was not read whole,
  which names the forms the reader rejects and the plain forms it reads.

[POS]
The model-facing half of the reader's contract. The reader's ``None`` answer is not a verdict on the script: it means
the host could not follow it, and for a script that pays the cost is not one more approval but a call the server
refuses whatever a person approved, after the calls before it have run. A refusal that says only "refused" leaves the
model nothing to change, so this text says why, what already happened and which plain form to write instead. Every form
it names is checked against the reader in ``tests/agent/security/test_refusal_text_contract.py``; the modules come from
the vocabulary, so the list cannot drift from it.
"""

from __future__ import annotations

from myrm_agent_harness.agent.security.ptc_script.vocabulary import MODULE_ATTRIBUTES

UNREADABLE_SCRIPT_REFUSAL = (
    "Spend guard: the host could not read this script as a whole, so no approval covers its call to a tool that looks "
    "like a payment or transfer. Calls the script made before this one have already run and are not undone: do not run "
    "the same script again, and write only the work that remains. Use the plain form the reader accepts: named imports "
    "(`from skills.<skill> import <function>`), the standard modules "
    f"{', '.join(sorted(MODULE_ATTRIBUTES))}, and builtins such as `print`, `len`, `isinstance` and `sorted`. "
    "The reader rejects `type()`, `getattr`, `open`, `sys`, `inspect` and double-underscore attributes; where you "
    "would use `type()`, use `isinstance`. A person has to approve the rewritten script. If it cannot be written that "
    "way, tell the user instead of retrying."
)
