"""Text no file can be named by (a NUL byte, a lone surrogate) never makes a path helper raise (PTC repair roadmap R5).

``Path.resolve`` and ``os.stat`` raise ``ValueError`` for such text, not ``OSError``, so a helper that caught only
``OSError`` let it escape through the allow-always guard into the approval batch. Every public helper of
``core.security.path`` judges the text or refuses it by design; one added later must be listed below or exempted with
the reason it may raise.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from langchain_core.messages import ToolCall

import myrm_agent_harness.agent.security.approval_flow as approval_flow
import myrm_agent_harness.core.security.path as path_package
from myrm_agent_harness.agent.middlewares.approval._allow_always import protected_instruction_file_target
from myrm_agent_harness.agent.middlewares.approval.batch_processor import evaluate_tool_batch
from myrm_agent_harness.agent.middlewares.approval.helpers import reset_denial_counter
from myrm_agent_harness.agent.security.checks import check_path_policy
from myrm_agent_harness.agent.security.guards.taint_tracker import reset_taint_tracker
from myrm_agent_harness.agent.security.script_operand_verifier import compute_file_content_digest
from myrm_agent_harness.agent.security.types import DEFAULT_RULESET, PathPolicy, PermissionAction, SecurityConfig
from myrm_agent_harness.agent.security.workspace_trust.context import clear_workspace_trust_context
from myrm_agent_harness.core.security.path import (
    coerce_filesystem_path,
    container_relative,
    covers_dangerous_path,
    deny_form,
    exceeds_path_segment_limit,
    expand_home,
    find_existing_unicode_path,
    is_blocked_device_path,
    is_canonical_subpath,
    is_content_not_path,
    is_dangerous_path,
    is_evidence_readonly_file,
    is_executable_git_metadata_file,
    is_network_or_nt_path,
    is_oversized_path,
    is_protected_instruction_file,
    is_sensitive_file,
    is_special_file,
    is_within_boundary,
    network_path_refusal,
    opened_path,
    safe_join_path,
    spelled_path,
)
from myrm_agent_harness.core.security.path.pattern import (
    compile_path_pattern,
    first_matching_pattern,
    normalise_path_pattern,
    path_matches_pattern,
)
from myrm_agent_harness.core.security.path.respelling import generate_unicode_path_candidates
from myrm_agent_harness.core.security.path.rules import PROTECTED_INSTRUCTION_PATTERNS
from myrm_agent_harness.core.security.privacy import PrivacyLadderValidator, PrivacyScanVerdict
from myrm_agent_harness.core.security.spend_governance import (
    compute_script_content_hash,
    extract_script_file_target,
    verify_script_file_integrity,
)

# ``\udc80`` to ``\udcff`` are the bytes of an undecodable name and do name a file; the other lone surrogates do not.
UNNAMEABLE = (
    "a\x00b",
    "AGENTS.md\x00",
    "\x00",
    "/etc/\x00/passwd",
    "dir/\ud800/file",
    "\ud800",
    "~\x00/x",
    "~\udc00",
)
_BY_TEXT = pytest.mark.parametrize("text", UNNAMEABLE, ids=repr)

# Helpers that take the text as their only required argument.
_ONE_TEXT: tuple[Callable[[str], object], ...] = (
    coerce_filesystem_path,
    compile_path_pattern,
    container_relative,
    covers_dangerous_path,
    deny_form,
    exceeds_path_segment_limit,
    expand_home,
    find_existing_unicode_path,
    generate_unicode_path_candidates,
    is_blocked_device_path,
    is_content_not_path,
    is_dangerous_path,
    is_evidence_readonly_file,
    is_executable_git_metadata_file,
    is_network_or_nt_path,
    is_oversized_path,
    is_protected_instruction_file,
    is_sensitive_file,
    is_special_file,
    network_path_refusal,
    normalise_path_pattern,
)
# Helpers of two arguments, listed with the name the package exports; the partner is a real directory.
_TWO_ARGS = ("is_canonical_subpath", "is_within_boundary", "opened_path", "spelled_path")
# Public callables that may raise on such text, each for a stated reason.
_EXEMPT = {
    "open_directory_beneath": "opens a directory like open() and raises its own error type",
    "read_text_bounded": "reads a file like open() and raises FileNotFoundError or ValueError",
    "safe_join_path": "refuses a NUL byte with ValueError by design; see the join test below",
}


@pytest.fixture(autouse=True)
def _clean_batch_state() -> Iterator[None]:
    reset_denial_counter()
    reset_taint_tracker()
    approval_flow._allowlist = approval_flow.Allowlist()
    clear_workspace_trust_context()
    yield
    clear_workspace_trust_context()
    reset_taint_tracker()


class TestPathPackage:
    @_BY_TEXT
    @pytest.mark.parametrize("helper", _ONE_TEXT, ids=lambda helper: helper.__name__)
    def test_a_helper_of_one_text_judges_it_without_raising(self, helper: Callable[[str], object], text: str) -> None:
        helper(text)

    @_BY_TEXT
    def test_a_helper_of_two_texts_judges_either_without_raising(self, text: str, tmp_path: Path) -> None:
        partner = str(tmp_path)
        for child, parent in ((text, partner), (partner, text)):
            assert not is_canonical_subpath(child, parent)
            assert not is_within_boundary(child, parent)
        opened_path(text, partner)
        opened_path(text, None)
        opened_path("x.txt", text)
        spelled_path(text, partner)
        spelled_path(text, None)
        spelled_path("x.txt", text)

    @_BY_TEXT
    def test_the_patterns_judge_either_side_without_raising(self, text: str) -> None:
        assert first_matching_pattern(text, PROTECTED_INSTRUCTION_PATTERNS) is None
        assert not path_matches_pattern(text, "**/AGENTS.md")
        assert not path_matches_pattern("x/AGENTS.md", text)

    def test_every_public_callable_is_either_listed_or_exempt(self) -> None:
        public = {
            name
            for name in path_package.__all__
            if callable(getattr(path_package, name)) and not isinstance(getattr(path_package, name), type)
        }
        listed = {helper.__name__ for helper in _ONE_TEXT} | set(_TWO_ARGS) | set(_EXEMPT)
        assert public <= listed, f"classify the new public helper(s): {sorted(public - listed)}"

    @pytest.mark.parametrize("text", [text for text in UNNAMEABLE if "\x00" in text], ids=repr)
    def test_the_join_refuses_a_nul_byte_by_design(self, text: str, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match="Null byte"):
            safe_join_path(tmp_path, text)


class TestGatesBuiltOnTheHelpers:
    @_BY_TEXT
    def test_the_path_gate_refuses_the_text_before_anything_reads_it(self, text: str, tmp_path: Path) -> None:
        verdict, reason = check_path_policy(text, PathPolicy(forbidden_paths=(), access_roots=()), str(tmp_path))
        assert verdict == PermissionAction.DENY
        assert reason

    @_BY_TEXT
    @pytest.mark.parametrize("key", ["path", "file_path"])
    def test_the_allow_always_guard_finds_no_protected_file_in_it(self, text: str, key: str) -> None:
        assert protected_instruction_file_target("mcp__files__write_file", {key: text}) is None

    @_BY_TEXT
    def test_a_script_that_cannot_be_named_has_no_hash_and_no_digest(self, text: str) -> None:
        assert compute_script_content_hash(text) is None
        assert compute_file_content_digest(text) is None
        assert extract_script_file_target("bash_code_execute_tool", {"command": f"bash {text}"}) is None
        valid, reason = verify_script_file_integrity(text, "0" * 64)
        assert not valid
        assert reason

    @_BY_TEXT
    def test_the_privacy_ladder_fails_closed_on_it(self, text: str, tmp_path: Path) -> None:
        result = PrivacyLadderValidator(workspace_root=tmp_path).evaluate_path(text)
        assert result.verdict == PrivacyScanVerdict.FAIL_CLOSED
        assert result.violations

    @_BY_TEXT
    def test_the_privacy_ladder_refuses_it_as_a_workspace_root(self, text: str) -> None:
        with pytest.raises(ValueError, match="workspace_root cannot be resolved"):
            PrivacyLadderValidator(workspace_root=text)


@_BY_TEXT
@pytest.mark.asyncio
async def test_a_default_mode_batch_asks_about_the_tool_instead_of_crashing(text: str, tmp_path: Path) -> None:
    """An MCP write tool the engine cannot classify is read by its file arguments; such text must not abort the batch."""
    calls = [ToolCall(type="tool_call", name="mcp__files__write_file", args={"path": text}, id="c1")]
    approved, denied, pending = await evaluate_tool_batch(
        calls,
        SecurityConfig(ruleset=DEFAULT_RULESET),
        False,
        str(tmp_path),
        "unnameable-text",
        {0: "h"},
        None,
        (),
        None,
        is_interactive=True,
    )
    assert (len(approved), len(denied), len(pending)) == (0, 0, 1)
    extra_context = pending[0][4] or {}
    assert not extra_context.get("protected_instruction")
