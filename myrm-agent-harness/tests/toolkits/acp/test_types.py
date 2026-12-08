"""Tests for the ACP runtime types: RuntimeConfig, RuntimeEvent and StopReason."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from myrm_agent_harness.toolkits.acp.status_updates import StopReason
from myrm_agent_harness.toolkits.acp.types import (
    AcpErrorCode,
    RuntimeConfig,
    RuntimeEventType,
    create_event,
    delegation_session_id,
    normalize_roots,
    normalize_workspace,
)
from tests.toolkits.acp.host_paths import absolute, spelled

_REPO = absolute("work", "repo")


class TestRuntimeConfig:
    def test_defaults(self) -> None:
        cfg = RuntimeConfig(backend_type="acp", command="claude")
        assert cfg.command == "claude"
        assert cfg.args == []
        assert cfg.env is None
        assert cfg.timeout_seconds == 300
        assert cfg.permission_mode == "safe"
        assert cfg.max_response_chars == 50_000

    def test_custom_values(self) -> None:
        cfg = RuntimeConfig(
            backend_type="cli",
            command="codex",
            args=["--acp"],
            env={"MY_VAR": "1"},
            timeout_seconds=120,
            permission_mode="allow_all",
        )
        assert cfg.command == "codex"
        assert cfg.backend_type == "cli"
        assert cfg.timeout_seconds == 120
        assert cfg.permission_mode == "allow_all"

    def test_max_turns_default(self) -> None:
        cfg = RuntimeConfig(backend_type="acp", command="test")
        assert cfg.max_turns == 25

    def test_description_default(self) -> None:
        cfg = RuntimeConfig(backend_type="acp", command="test")
        assert cfg.description == ""

    def test_custom_max_turns_and_description(self) -> None:
        cfg = RuntimeConfig(
            backend_type="cli",
            command="claude",
            max_turns=50,
            description="A powerful coding agent",
        )
        assert cfg.max_turns == 50
        assert cfg.description == "A powerful coding agent"

    def test_max_turns_zero_disables(self) -> None:
        cfg = RuntimeConfig(backend_type="cli", command="claude", max_turns=0)
        assert cfg.max_turns == 0

    def test_frozen(self) -> None:
        cfg = RuntimeConfig(backend_type="acp", command="test")
        field = "command"
        with pytest.raises(AttributeError):
            setattr(cfg, field, "other")

    def test_a_config_carries_no_directory(self) -> None:
        # The directory a turn runs in belongs to the turn, so the same config can serve any number of workspaces.
        build: Callable[..., RuntimeConfig] = RuntimeConfig
        with pytest.raises(TypeError):
            build(backend_type="cli", command="claude", cwd="/work")


class TestNormalizeWorkspace:
    @pytest.mark.parametrize(
        "given",
        [_REPO, spelled("work", "repo", ""), spelled("work", "", "repo", ".", "sub", "..")],
    )
    def test_equal_directories_get_one_spelling(self, given: str) -> None:
        # The pool keys its backends by this spelling, so two spellings of one directory must not split them.
        assert normalize_workspace(given) == _REPO

    @pytest.mark.parametrize("relative", ["", ".", "repo", "../repo", "~/repo"])
    def test_relative_paths_are_rejected(self, relative: str) -> None:
        # A relative path would silently resolve against whatever directory the host process happens to be in.
        with pytest.raises(ValueError, match="absolute path"):
            normalize_workspace(relative)


class TestNormalizeRoots:
    def test_the_folders_come_back_in_the_order_given_each_in_its_one_spelling(self) -> None:
        given = [spelled("b", ""), spelled("a", "", "x", ".", "y", ".."), spelled("c")]

        assert normalize_roots(_REPO, given) == (absolute("b"), absolute("a", "x"), absolute("c"))

    def test_a_folder_named_twice_in_any_spelling_is_kept_once_where_it_was_first_named(self) -> None:
        given = [spelled("a"), spelled("b"), spelled("a", ""), spelled(".", "a"), spelled("b", "x", "..")]

        assert normalize_roots(_REPO, given) == (absolute("a"), absolute("b"))

    def test_the_folder_the_turn_starts_in_is_not_an_extra_one(self) -> None:
        other = absolute("work", "other")

        assert normalize_roots(_REPO, [spelled("work", "repo", ""), other]) == (other,)

    def test_no_folder_is_nothing_to_attach(self) -> None:
        assert normalize_roots(_REPO, []) == ()

    @pytest.mark.parametrize("relative", ["", ".", "repo", "../repo", "~/repo"])
    def test_a_relative_folder_is_rejected(self, relative: str) -> None:
        # The same rule as the workspace: a relative path would resolve against whatever directory the host is in.
        with pytest.raises(ValueError, match="absolute path"):
            normalize_roots(_REPO, [absolute("a"), relative])


class TestDelegationSessionId:
    def test_a_scope_names_the_session_of_that_scope(self) -> None:
        assert delegation_session_id("claude", "chat-1") == "claude-chat-1"

    @pytest.mark.parametrize("no_scope", [None, ""])
    def test_without_a_scope_the_agent_has_one_default_session(self, no_scope: str | None) -> None:
        assert delegation_session_id("claude", no_scope) == "claude-default"
        assert delegation_session_id("claude") == "claude-default"

    def test_agents_and_scopes_never_share_a_session(self) -> None:
        names = {delegation_session_id(agent, scope) for agent in ("claude", "codex") for scope in ("a", "b", None)}
        assert len(names) == 6


class TestRuntimeEvent:
    def test_create_event(self) -> None:
        event = create_event(RuntimeEventType.TEXT_DELTA, "sess-1", content="hello")
        assert event.type == RuntimeEventType.TEXT_DELTA
        assert event.data["content"] == "hello"
        assert event.session_id == "sess-1"
        assert event.timestamp > 0

    def test_event_types_count(self) -> None:
        assert len(RuntimeEventType) == 8

    def test_error_codes_count(self) -> None:
        assert len(AcpErrorCode) == 7
        assert AcpErrorCode.CANCELLED.value == "cancelled"
        assert AcpErrorCode.BACKEND_NOT_FOUND.value == "backend_not_found"


class TestStopReason:
    @pytest.mark.parametrize("reason", list(StopReason))
    def test_a_reason_is_recognized_by_the_text_an_agent_reports(self, reason: StopReason) -> None:
        assert StopReason.of(reason.value) is reason

    @pytest.mark.parametrize("unknown", ["something_new", "", None, 5, {"stop": "end_turn"}])
    def test_anything_else_is_not_a_reason(self, unknown: object) -> None:
        assert StopReason.of(unknown) is None

    def test_only_the_endings_the_user_must_hear_about_have_a_notice(self) -> None:
        assert {reason: reason.notice for reason in StopReason} == {
            StopReason.END_TURN: None,
            StopReason.CANCELLED: None,
            StopReason.MAX_TOKENS: "max_tokens",
            StopReason.MAX_TURN_REQUESTS: "turn_limit",
            StopReason.REFUSAL: "refusal",
        }
