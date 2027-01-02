"""The reason an engine decision asks the human, tagged with a stable code the approval card words in the user's language.

[INPUT]
- core.security.credential_binding::CredentialBinding (POS: where a saved login may be filled, named in the fill's ask)
- core.security.credential_vault::get_global_credential_vault (POS: the binding the vault holds for a credential label)

[OUTPUT]
- ApprovalReasonCode: the stable code of each engine decision that waits for a human answer
- CodedReason: the English reason text (for the model and the audit trail) that remembers its code and subject
- HUMAN_ONLY_CODES / is_human_only: the asks no automatic approver may settle
- is_protected_instruction_write: whether an ask is the one for a write to a protected instruction file
- credential_fill_reason: the ask for filling a saved login, subject the credential's label and where the vault binds it

[POS]
The seam between the engine, which writes a reason once in English, and the cards (web, channel), which word the
same decision in the viewer's language. The code is read by whoever renders the card; the text is never parsed. The
same code tells the automatic approvers (YOLO mode, the AI security reviewer, an approval expiry) and the allowlist
which asks are not theirs to answer, and the approval stages which ask is a write to an instruction file.
"""

from __future__ import annotations

from enum import StrEnum
from typing import TypeGuard

from myrm_agent_harness.core.security.credential_binding import CredentialBinding
from myrm_agent_harness.core.security.credential_vault import get_global_credential_vault


class ApprovalReasonCode(StrEnum):
    """Why the engine pauses a call for a human answer. Values are the wire form; cards key their copy on them."""

    PATH_OUTSIDE_ZONES = "path_outside_zones"
    PATH_READ_ONLY = "path_read_only"
    PROTECTED_INSTRUCTION_WRITE = "protected_instruction_write"
    GIT_METADATA_WRITE = "git_metadata_write"
    SENSITIVE_FILE = "sensitive_file"
    DOMAIN_REQUIRES_APPROVAL = "domain_requires_approval"
    SHELL_THREAT = "shell_threat"
    CREDENTIAL_FILL = "credential_fill"


# The writes that decide what runs for the user later without their further say: the instruction files every session
# obeys, and the hooks and settings git runs by itself; and a fill of a saved login, which hands a secret to the page
# the agent is on. The automatic approvers judge a call by what the model says about it, a page the agent just read can
# have written that text, and an allowlist entry answers for a call the user saw earlier, so a person alone answers these.
HUMAN_ONLY_CODES: frozenset[ApprovalReasonCode] = frozenset(
    {
        ApprovalReasonCode.PROTECTED_INSTRUCTION_WRITE,
        ApprovalReasonCode.GIT_METADATA_WRITE,
        ApprovalReasonCode.CREDENTIAL_FILL,
    }
)


class CodedReason(str):
    """An engine reason that also carries which decision wrote it (``code``) and what it is about (``subject``: a path, file name or domain, or what the shell analyzer found).

    It is the text itself, so every consumer of a reason string keeps working. Any rewording of it (a prefix, an
    appended note) yields a plain ``str``, which drops the code: a card shows a code only for text the engine wrote
    as it stands.
    """

    code: ApprovalReasonCode
    subject: str

    def __new__(cls, text: str, code: ApprovalReasonCode, subject: str = "") -> CodedReason:
        reason = super().__new__(cls, text)
        reason.code = code
        reason.subject = subject
        return reason

    def __reduce__(self) -> tuple[type[CodedReason], tuple[str, ApprovalReasonCode, str]]:
        # Copying and pickling rebuild through ``__new__``, which needs the code and the subject as well as the text.
        return type(self), (str(self), self.code, self.subject)


def is_human_only(reason: str) -> TypeGuard[CodedReason]:
    """Whether the engine asked ``reason`` as it stands under a code in ``HUMAN_ONLY_CODES``.

    A reworded reason is a plain ``str`` with no code, so it is never human-only: the code is the engine's alone.
    A true answer also gives the ask's code and subject.
    """
    return isinstance(reason, CodedReason) and reason.code in HUMAN_ONLY_CODES


def is_protected_instruction_write(reason: str) -> TypeGuard[CodedReason]:
    """Whether the engine asked ``reason`` as it stands for a write to a protected instruction file.

    The same contract as ``is_human_only``: the code is read, the English text never is. A true answer also gives the
    ask's subject, the file name.
    """
    return isinstance(reason, CodedReason) and reason.code is ApprovalReasonCode.PROTECTED_INSTRUCTION_WRITE


def credential_fill_reason(label: str) -> CodedReason:
    """The ask for filling a saved login; its subject names the credential and the site or app the vault binds it to.

    The secret never reaches the reason: it stays in the vault until the fill is approved. The destination is the binding
    the vault holds now; each fill checks the page or app in front against it again, so a binding changed while the ask
    waits is the one the fill follows.
    """
    binding = get_global_credential_vault().binding_of(label)
    return CodedReason(
        "Filling a saved credential requires approval",
        ApprovalReasonCode.CREDENTIAL_FILL,
        f"{label} ({_binding_destination(binding)})",
    )


def _binding_destination(binding: CredentialBinding | None) -> str:
    if binding is None:
        return "not in the vault"
    apps = f"app {binding.desktop_app_id}" if binding.desktop_app_id else None
    places = [place for place in (binding.origin, apps) if place]
    return ", ".join(places) or "not bound to a site or app"
