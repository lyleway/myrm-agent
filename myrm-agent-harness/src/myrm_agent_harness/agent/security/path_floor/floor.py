"""The MCP path floor: one verdict on every path a tool call's parameters name.

A call to an MCP tool is forwarded to a server, so the host cannot know what the server will open. The floor
therefore judges every text of the parameters that is, or looks like, a path, the way the file tools' own checks do and
in the strictest mode: as a write, with no zone widened by a grant. It refuses what no approval may allow (a forbidden
zone, a protected instruction or git hook file, a device, pipe or socket, a network or device-namespace spelling, a
``file:`` URL whose reading is ambiguous) and lets every other path through to the server.

Each text is judged in two readings, because each reading shows what the other cannot. The physical reading is the file
the operating system opens (links followed, so ``lnk -> /etc`` is seen). The lexical reading is the path the text spells
(``a/../AGENTS.md`` is ``AGENTS.md`` even where a link makes the physical file another one). Either refused refuses the
text. A reading too deep or long to be checked whole is folded (see ``fold``). Every reading costs from a budget that is
spent by the segments it resolves to, so a call cannot make the host resolve without bound.

[INPUT]
- .candidates::candidate_texts, TooManyLeavesError (POS: the texts of a call's parameters that are judged as paths)
- .file_url::FileUrlRefusal, NormalizedText (POS: the one spelling every text is read in)
- .fold::count_segments, fold_head, fold_path, lexical_reading, needs_fold (POS: bounded readings of a deep path)
- agent.security.checks::check_path_policy (POS: the verdict for one host path)
- agent.security.approval_reason::CodedReason, is_human_only (POS: the asks no approval may settle, and the ask itself)
- agent.security.path_security (POS: path predicates and the file a typed path opens)
- observability.metrics.security_metrics::record_floor_hit (POS: counts a decision the floor takes on its own)

[OUTPUT]
- path_floor_refusal(params, policy, workspace_root) -> Refusal | None: the refusal of a call, or None to let it through
- Refusal: the fixed English message of a refusal, and the engine's own ask when only a person could settle the path
- HUMAN_ONLY_MESSAGE: the message of a refusal for a protected instruction, git hook or git config file
- CALL_BUDGET, READING_COST: what one call may spend and what each reading costs besides its segments

[POS]
The runtime enforcement point for the paths of MCP tool calls, for a script's call at the IPC server and for a model's
direct call in the permission engine; it is synchronous and pure (file-system reads only), so the caller decides where
it runs.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, replace

from myrm_agent_harness.agent.security.approval_reason import CodedReason, is_human_only
from myrm_agent_harness.agent.security.checks import check_path_policy
from myrm_agent_harness.agent.security.path_floor.candidates import TooManyLeavesError, candidate_texts
from myrm_agent_harness.agent.security.path_floor.file_url import FileUrlRefusal, NormalizedText
from myrm_agent_harness.agent.security.path_floor.fold import (
    count_segments,
    fold_head,
    fold_path,
    lexical_reading,
    needs_fold,
)
from myrm_agent_harness.agent.security.path_security import (
    MAX_PATH_LENGTH,
    exceeds_path_segment_limit,
    is_network_or_nt_path,
    is_special_file,
    opened_path,
    spelled_path,
)
from myrm_agent_harness.agent.security.types import PathPolicy, PermissionAction
from myrm_agent_harness.observability.metrics.security_metrics import record_floor_hit

__all__ = ("CALL_BUDGET", "HUMAN_ONLY_MESSAGE", "READING_COST", "Refusal", "path_floor_refusal")

# What one call may spend, in segments: each reading costs ``READING_COST`` and the segments of the path it resolves to.
# About 1.3 s of CPU in the worst case measured; the values await calibration against real traffic.
CALL_BUDGET = 2_048
READING_COST = 6

_PREFIX = "Path policy violation: "
# Told to the model by the IPC server and by the approval stage that previews it: the floor judges every named path as a
# write, so a script cannot read these files either, and it has no approval step to ask for them. The model needs to be
# told to stop and hand the matter to the user rather than look for another route.
HUMAN_ONLY_MESSAGE = (
    _PREFIX
    + "a script can neither read nor change protected instruction files (`AGENTS.md`, `CLAUDE.md` and the like) or git "
    "hook and config files, and it has no approval step for them. Do not retry or look for another route: tell the "
    "user which file you could not open and ask them to paste the part you need"
)


@dataclass(frozen=True, slots=True)
class Refusal:
    """A call the floor refuses: the fixed English *message* and, for a path only a person may settle, the engine's *ask*.

    The ask is what ``check_path_policy`` said about the path (a ``CodedReason`` under a human-only code). A caller
    that has an approval channel puts the ask to a person; a caller that has none refuses with the message.
    """

    message: str
    ask: CodedReason | None = None


_TOO_LARGE = Refusal(_PREFIX + "the paths in this call are too large to check")
_FILE_URL = Refusal(
    _PREFIX + "a file: URL is accepted only as file:///absolute/path with plain characters; use a plain path instead"
)
_SPECIAL = Refusal(_PREFIX + "a device, pipe or socket cannot be used as a path in a script")
_NETWORK = Refusal(_PREFIX + "network share and NT namespace paths are not accessible")
_DEVICE_NAMESPACE = Refusal(_PREFIX + "device namespace paths are not accessible")
_UNRESOLVABLE = Refusal(_PREFIX + "a path holds a NUL byte or an unpaired surrogate and names no file")

# The longest part of a reason the floor passes on: a reason names the path it is about, and a path can be 10 MiB.
_MAX_REASON = 300

_DEVICE_NAMESPACE_PREFIXES = ("//./", "//?/")
_LONE_SURROGATE = re.compile("[\ud800-\udfff]")


class _Floor:
    """The state of one call: the policy it is judged against and what is left of its budget."""

    def __init__(self, policy: PathPolicy, workspace_root: str | None) -> None:
        # No grant widens what a script may reach, and no zone but the forbidden ones refuses: a path outside the
        # workspace is asked about, which the floor lets through.
        self._policy = replace(policy, access_roots=(), allow_directory_grants=True)
        self._root = workspace_root or None
        self._remaining = CALL_BUDGET
        self._head: int | None = None

    def judge(self, read: NormalizedText | FileUrlRefusal) -> Refusal | None:
        """The refusal for one candidate, or ``None``."""
        if isinstance(read, FileUrlRefusal):
            record_floor_hit(read.kind)
            return _FILE_URL
        if read.from_file_url:
            record_floor_hit("file_url_allowed")
        return self._spelling_refusal(read.text) or self._reading_refusal(read.text)

    @staticmethod
    def _spelling_refusal(text: str) -> Refusal | None:
        """Refuse a spelling no reading can make safe, decided on the text before any file is touched."""
        if is_network_or_nt_path(text):
            return _NETWORK
        if text[:4].replace("\\", "/") in _DEVICE_NAMESPACE_PREFIXES:
            return _DEVICE_NAMESPACE
        if "\x00" in text or _LONE_SURROGATE.search(text):
            return _UNRESOLVABLE
        return None

    def _reading_refusal(self, text: str) -> Refusal | None:
        root = self._root
        spelled = spelled_path(text, root)
        physical = opened_path(text, root) if len(text) <= MAX_PATH_LENGTH else None
        if physical is None and len(text) <= MAX_PATH_LENGTH:
            return _UNRESOLVABLE
        lexical = lexical_reading(spelled)

        # A device, pipe or socket is no file to read or write, and no approval makes it one. Both readings are asked: a
        # link before a ``..`` leads the OS elsewhere than the spelling does. Neither depends on the process's directory.
        if physical is not None and is_special_file(physical):
            return self._special_file()
        if len(spelled) <= MAX_PATH_LENGTH:
            plain = lexical if "\\" not in spelled else os.path.normpath(spelled)
            if is_special_file(plain, follow_symlinks=True):
                return self._special_file()

        if len(text) <= MAX_PATH_LENGTH and not exceeds_path_segment_limit(text):
            refusal = self._send(text, physical)
            if refusal is None and lexical != spelled:
                record_floor_hit("lexical_read_short_text")
                refusal = self._send(lexical, None)
            return refusal
        if physical is not None and (refusal := self._send_folded(physical, physical)) is not None:
            return refusal
        return self._send_folded(lexical, None)

    @staticmethod
    def _special_file() -> Refusal:
        record_floor_hit("special_file")
        return _SPECIAL

    def _send_folded(self, reading: str, resolved: str | None) -> Refusal | None:
        """Judge a reading too deep or long to be checked whole by its fold."""
        if needs_fold(reading):
            if self._head is None:
                self._head = fold_head(self._policy)
            folded = fold_path(reading, self._head)
            if folded is None:
                record_floor_hit("fold_over_limit")
                return _TOO_LARGE
            if folded != reading:
                record_floor_hit("fold_applied")
                reading, resolved = folded, None
        return self._send(reading, resolved)

    def _send(self, reading: str, resolved: str | None) -> Refusal | None:
        """Charge a reading to the budget, then ask the path policy about it as a write."""
        if resolved is None:
            resolved = opened_path(reading, self._root)
            if resolved is None:
                return _UNRESOLVABLE
        cost = READING_COST + count_segments(resolved)
        if cost > self._remaining:
            record_floor_hit("budget_exhausted")
            return _TOO_LARGE
        self._remaining -= cost

        action, reason = check_path_policy(reading, self._policy, self._root, require_write=True)
        if action is PermissionAction.DENY:
            return Refusal(_PREFIX + (reason if len(reason) <= _MAX_REASON else reason[:_MAX_REASON] + " [truncated]"))
        if action is PermissionAction.ASK and is_human_only(reason):
            return Refusal(HUMAN_ONLY_MESSAGE, ask=reason)
        return None


def path_floor_refusal(params: dict[str, object], policy: PathPolicy, workspace_root: str | None) -> Refusal | None:
    """The refusal of a tool call whose parameters name a path no script may reach, or ``None``.

    *policy* is the run's own; the floor refuses what it forbids, and a protected or special file whatever it says.
    """
    floor = _Floor(policy, workspace_root)
    try:
        for read in candidate_texts(params):
            refusal = floor.judge(read)
            if refusal is not None:
                return refusal
    except TooManyLeavesError:
        record_floor_hit("budget_exhausted")
        return _TOO_LARGE
    return None
