"""A DriverSpec that contradicts itself cannot be built, and what a spec derives from its facts.

Each rule is shown by building the real spec of a known agent with one fact changed: the spec is rejected for that
fact, and for no other.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.acp.drivers import AcpAdapter, DriverSpec, PermissionFlags, driver_for
from myrm_agent_harness.toolkits.acp.drivers.spec import InlineConfig
from myrm_agent_harness.toolkits.acp.types import PermissionMode
from tests.toolkits.acp.host_paths import absolute

_APPROVAL_FLAGS = PermissionFlags(
    names=frozenset({"-y", "--yolo", "--approval-mode"}), value_names=frozenset({"--approval-mode"})
)
_BRIDGE = AcpAdapter(package="gemini-acp-bridge", version="1.2.3", executable="gemini-acp")


def _spec(backend: str) -> DriverSpec:
    spec = driver_for(backend)
    assert spec is not None
    return spec


def _inline_config(backend: str) -> InlineConfig:
    config = _spec(backend).inline_config
    assert config is not None
    return config


class TestWhatACliAgentIs:
    @pytest.mark.parametrize("backend", ["Claude", "claude.cmd", "/usr/bin/claude", "", " ", "cl aude", "-claude"])
    def test_a_backend_is_the_bare_lowercase_name_of_its_executable(self, backend: str) -> None:
        with pytest.raises(ValueError, match="bare lowercase name of its executable"):
            replace(_spec("claude"), backend=backend)

    @pytest.mark.parametrize("field", ["title", "default_name", "description", "npm_package"])
    @pytest.mark.parametrize("blank", ["", "   "])
    def test_what_a_person_and_the_installer_need_to_know_is_never_blank(self, field: str, blank: str) -> None:
        # The field is chosen by name, which the checker cannot follow; a loose callable carries the change.
        rebuild: Callable[..., DriverSpec] = replace
        with pytest.raises(ValueError, match=f"{field} must not be blank"):
            rebuild(_spec("claude"), **{field: blank})

    def test_every_problem_is_reported_at_once_with_the_agent_it_is_in(self) -> None:
        with pytest.raises(ValueError, match="'claude' contradicts itself") as raised:
            replace(_spec("claude"), title="", npm_package="", permission_flags=None)

        assert "title, npm_package must not be blank" in str(raised.value)
        assert "needs permission_flags" in str(raised.value)

    def test_a_cli_agent_maps_every_permission_mode_exactly_once(self) -> None:
        claude = _spec("claude")
        safe_only = claude.permission_mode_args[:1]

        for mapping in (safe_only, (), (*claude.permission_mode_args, *safe_only)):
            with pytest.raises(ValueError, match="maps every permission mode exactly once"):
                replace(claude, permission_mode_args=mapping)

    @pytest.mark.parametrize("args", [(), ("--something-else", "x")])
    def test_a_mode_starts_with_a_flag_the_host_owns_or_a_configured_one_would_repeat_it(
        self, args: tuple[str, ...]
    ) -> None:
        claude = _spec("claude")
        other_modes = tuple(mode for mode in claude.permission_mode_args if mode[0] != "safe")

        with pytest.raises(ValueError, match="mode 'safe' must start with a flag of permission_flags"):
            replace(claude, permission_mode_args=(("safe", args), *other_modes))

    def test_a_cli_agent_may_have_no_baseline_launch_args(self) -> None:
        assert replace(_spec("claude"), launch_args=()).launch_args == ()


class TestWhatAnAgentThatAsksTheHostIs:
    @pytest.mark.parametrize("backend", ["claude", "gemini"])
    def test_an_agent_the_host_launches_by_flags_needs_the_flags_it_owns(self, backend: str) -> None:
        with pytest.raises(ValueError, match="needs permission_flags"):
            replace(_spec(backend), permission_flags=None)

    def test_an_app_server_agent_has_no_permission_flags(self) -> None:
        with pytest.raises(ValueError, match="has no permission flags"):
            replace(_spec("codex"), permission_flags=_APPROVAL_FLAGS)

    @pytest.mark.parametrize("backend", ["gemini", "codex"])
    def test_only_a_cli_agent_has_a_permission_mode_mapping(self, backend: str) -> None:
        mapping: tuple[tuple[PermissionMode, tuple[str, ...]], ...] = (
            ("safe", ("--approval-mode", "plan")),
            ("allow_all", ("--approval-mode", "yolo")),
        )

        with pytest.raises(ValueError, match="only a CLI agent has permission_mode_args"):
            replace(_spec(backend), permission_mode_args=mapping)

    @pytest.mark.parametrize("ask_mode", [None, "", "  "])
    def test_an_acp_agent_names_the_session_mode_in_which_it_asks(self, ask_mode: str | None) -> None:
        with pytest.raises(ValueError, match="needs the session mode it reports once it asks the host"):
            replace(_spec("gemini"), acp_ask_mode=ask_mode)

    @pytest.mark.parametrize("backend", ["claude", "codex"])
    def test_only_an_acp_agent_has_an_ask_mode(self, backend: str) -> None:
        with pytest.raises(ValueError, match="only an ACP agent has an acp_ask_mode"):
            replace(_spec(backend), acp_ask_mode="default")

    @pytest.mark.parametrize("backend", ["claude", "codex"])
    def test_only_an_acp_agent_has_a_minimum_version(self, backend: str) -> None:
        with pytest.raises(ValueError, match="only an ACP agent has a minimum_version"):
            replace(_spec(backend), minimum_version=(1, 0, 0))

    @pytest.mark.parametrize("backend", ["claude", "codex"])
    def test_only_an_acp_agent_takes_extra_folders_in_its_session(self, backend: str) -> None:
        with pytest.raises(ValueError, match="only an ACP agent takes extra folders in its session"):
            replace(_spec(backend), roots_at_create_only=True)

    @pytest.mark.parametrize("backend", ["claude", "gemini"])
    def test_only_an_acp_agent_run_through_an_adapter_has_a_bridge_state(self, backend: str) -> None:
        with pytest.raises(ValueError, match="only an ACP agent run through an adapter has bridge_state"):
            replace(_spec(backend), bridge_state=True)

    def test_the_adapter_of_pi_keeps_the_index_every_account_shares(self) -> None:
        assert _spec("pi").bridge_state

    @pytest.mark.parametrize("backend", ["gemini", "qwen"])
    @pytest.mark.parametrize("floor", [None, (1, 2, 3)])
    def test_an_acp_agent_may_name_a_floor_or_none(self, backend: str, floor: tuple[int, int, int] | None) -> None:
        assert replace(_spec(backend), minimum_version=floor).minimum_version == floor

    @pytest.mark.parametrize("backend", ["gemini", "qwen", "codex"])
    def test_an_agent_that_is_not_a_cli_process_needs_the_args_that_start_it(self, backend: str) -> None:
        with pytest.raises(ValueError, match="needs the launch_args that start it"):
            replace(_spec(backend), launch_args=())


class TestWhatAnAgentThatGivesNoProofThatItAsksIs:
    """An ACP agent that is reached through an adapter, and one nothing a session reports could show to ask."""

    def test_an_acp_agent_may_declare_that_nothing_shows_that_it_asks(self) -> None:
        spec = replace(_spec("gemini"), acp_ask_mode=None, acp_no_ask_proof=True)

        assert spec.acp_no_ask_proof
        assert spec.acp_ask_mode is None

    @pytest.mark.parametrize("ask_mode", ["default", "", "  "])
    def test_an_acp_agent_has_one_proof_that_it_asks_not_two(self, ask_mode: str) -> None:
        with pytest.raises(ValueError, match="not both"):
            replace(_spec("gemini"), acp_ask_mode=ask_mode, acp_no_ask_proof=True)

    def test_an_acp_agent_with_neither_proof_is_told_both_ways_to_give_one(self) -> None:
        with pytest.raises(
            ValueError, match=r"\(acp_ask_mode\), or the declaration that it has none \(acp_no_ask_proof\)"
        ):
            replace(_spec("gemini"), acp_ask_mode=None)

    @pytest.mark.parametrize("backend", ["claude", "codex"])
    def test_only_an_acp_agent_declares_that_nothing_shows_that_it_asks(self, backend: str) -> None:
        with pytest.raises(ValueError, match="only an ACP agent has an acp_no_ask_proof"):
            replace(_spec(backend), acp_no_ask_proof=True)

    @pytest.mark.parametrize("backend", ["claude", "codex"])
    def test_only_an_acp_agent_has_an_adapter(self, backend: str) -> None:
        with pytest.raises(ValueError, match="only an ACP agent has an adapter"):
            replace(_spec(backend), adapter=_BRIDGE)

    def test_an_agent_with_an_adapter_needs_no_launch_args_of_its_own(self) -> None:
        assert replace(_spec("gemini"), launch_args=(), adapter=_BRIDGE).launch_args == ()

    def test_an_adapter_is_installed_at_its_pinned_release(self) -> None:
        assert _BRIDGE.install_spec == "gemini-acp-bridge@1.2.3"

    @pytest.mark.parametrize("version", ["latest", "1.2", "^1.2.3", "1.2.3-beta.1", ""])
    def test_an_adapter_is_one_exact_release(self, version: str) -> None:
        with pytest.raises(ValueError, match="must be one exact release"):
            replace(_spec("gemini"), adapter=replace(_BRIDGE, version=version))

    @pytest.mark.parametrize("executable", ["Gemini-ACP", "bin/gemini-acp", "gemini-acp.cmd", ""])
    def test_an_adapter_runs_as_the_bare_lowercase_name_of_its_file(self, executable: str) -> None:
        with pytest.raises(ValueError, match="bare lowercase name of its file"):
            replace(_spec("gemini"), adapter=replace(_BRIDGE, executable=executable))

    def test_an_adapter_names_its_package(self) -> None:
        with pytest.raises(ValueError, match="must name its npm package"):
            replace(_spec("gemini"), adapter=replace(_BRIDGE, package="  "))

    def test_an_adapter_is_another_executable_than_the_agent_itself(self) -> None:
        with pytest.raises(ValueError, match="another executable than the agent's own"):
            replace(_spec("gemini"), adapter=replace(_BRIDGE, executable="gemini"))


class TestPermissionFlags:
    def test_a_flag_that_takes_a_value_is_a_flag_of_the_set(self) -> None:
        with pytest.raises(ValueError, match=r"must be flags of the set: \['--mode'\]"):
            PermissionFlags(names=frozenset({"--yolo"}), value_names=frozenset({"--mode"}))

    def test_the_flags_are_taken_out_with_the_value_of_the_one_that_takes_it(self) -> None:
        kept, removed = _APPROVAL_FLAGS.strip(["--approval-mode", "yolo", "-m", "pro", "--yolo", "--sandbox=true"])

        assert kept == ["-m", "pro", "--sandbox=true"]
        assert removed == ["--approval-mode", "yolo", "--yolo"]

    def test_the_inline_spelling_of_a_flag_that_takes_a_value_is_taken_out_too(self) -> None:
        assert _APPROVAL_FLAGS.strip(["--approval-mode=yolo", "-m", "pro"]) == (["-m", "pro"], ["--approval-mode=yolo"])

    def test_a_flag_that_takes_no_value_leaves_the_arg_after_it_alone(self) -> None:
        assert _APPROVAL_FLAGS.strip(["-y", "keep"]) == (["keep"], ["-y"])

    def test_nothing_is_taken_out_of_args_without_such_a_flag(self) -> None:
        assert _APPROVAL_FLAGS.strip([]) == ([], [])
        assert _APPROVAL_FLAGS.strip(["--sandbox", "-m", "pro"]) == (["--sandbox", "-m", "pro"], [])

    def test_an_agent_without_flags_is_given_its_args_back(self) -> None:
        args = ["-c", 'model="o3"', "--yolo"]

        assert _spec("codex").strip_permission_flags(args) == (args, [])

    def test_a_flag_is_the_host_s_for_one_agent_and_the_user_s_for_another(self) -> None:
        args = ["-c", 'model="o3"', "--yolo"]

        assert _spec("gemini").strip_permission_flags(args) == (["-c", 'model="o3"'], ["--yolo"])
        assert _spec("claude").strip_permission_flags(args) == (args, [])
        assert _spec("claude").strip_permission_flags(["--full-auto", "-p"]) == (["-p"], ["--full-auto"])


class TestWhatASpecDerives:
    def test_the_permission_modes_of_a_cli_agent_and_the_args_of_each(self) -> None:
        claude = _spec("claude")

        assert claude.permission_modes == ("safe", "allow_all")
        assert claude.permission_args("safe") == ("--permission-mode", "default")
        assert claude.permission_args("allow_all") == ("--permission-mode", "bypassPermissions")
        assert claude.permission_args("plan") is None

    @pytest.mark.parametrize("backend", ["codex", "gemini", "qwen"])
    def test_an_agent_that_is_not_a_cli_process_has_no_mode_to_map(self, backend: str) -> None:
        assert _spec(backend).permission_modes == ()
        assert _spec(backend).permission_args("safe") is None

    def test_the_home_of_an_agent_is_where_its_variable_points_or_under_the_user_home(self) -> None:
        codex = _spec("codex")

        assert codex.resolve_home({"HOME": "/home/u"}) == Path("/home/u/.codex")
        assert codex.resolve_home({"HOME": "/home/u", "CODEX_HOME": "/persistent/.codex"}) == Path("/persistent/.codex")

    def test_a_variable_that_stands_in_for_the_user_home_leaves_the_agent_its_own_subdirectory(self) -> None:
        gemini = _spec("gemini")

        work = absolute("accounts", "work")

        assert gemini.resolve_home({"HOME": "/home/u", "GEMINI_CLI_HOME": work}) == Path(work) / ".gemini"
        assert gemini.isolated_env(Path(work)) == {"GEMINI_CLI_HOME": work, "GEMINI_FORCE_FILE_STORAGE": "true"}
        assert gemini.relocation_vars == ("GEMINI_CLI_HOME", "GEMINI_FORCE_FILE_STORAGE")

    def test_a_login_for_a_browser_elsewhere_uses_the_remote_args_when_the_agent_has_them(self) -> None:
        codex = _spec("codex")

        assert codex.login_command(remote=False) == ("login",)
        assert codex.login_command(remote=True) == ("login", "--device-auth")
        assert _spec("claude").login_command(remote=True) == _spec("claude").login_command(remote=False)


class TestTheInlineConfigAndTheLoginMarker:
    """What the host can own inside an inline config, and the login marker that a credential file alone does not prove."""

    @pytest.mark.parametrize("env", ["", "1BAD", "bad-name", "BAD NAME"])
    def test_an_inline_config_is_carried_by_an_environment_variable_name(self, env: str) -> None:
        with pytest.raises(ValueError, match="must be an environment variable name"):
            replace(_spec("opencode"), inline_config=replace(_inline_config("opencode"), env=env))

    def test_an_inline_config_owns_at_least_one_path(self) -> None:
        with pytest.raises(ValueError, match="must own at least one path"):
            replace(_spec("opencode"), inline_config=replace(_inline_config("opencode"), owned=()))

    @pytest.mark.parametrize("path", [(), ("",), ("permission", " ")])
    def test_every_key_of_an_owned_path_is_named(self, path: tuple[str, ...]) -> None:
        with pytest.raises(ValueError, match="must name its keys"):
            replace(_spec("opencode"), inline_config=replace(_inline_config("opencode"), owned=((path, "{}"),)))

    def test_an_owned_value_is_the_json_the_host_writes(self) -> None:
        with pytest.raises(ValueError, match="is not JSON"):
            replace(
                _spec("opencode"),
                inline_config=replace(_inline_config("opencode"), owned=((("permission",), "ask"),)),
            )

    @pytest.mark.parametrize("marker_file", [absolute("etc", "config.toml"), "../config.toml", "credentials/../../x"])
    def test_a_login_marker_names_a_file_inside_the_home(self, marker_file: str) -> None:
        with pytest.raises(ValueError, match="names a file inside the home"):
            replace(_spec("kimi"), login_marker=(marker_file, "text"))

    def test_a_login_marker_names_the_text_the_file_must_hold(self) -> None:
        with pytest.raises(ValueError, match="names a file inside the home"):
            replace(_spec("kimi"), login_marker=("config.toml", "   "))

    def test_a_login_marker_refines_credential_files_so_an_agent_without_them_has_none(self) -> None:
        with pytest.raises(ValueError, match="a login marker refines the credential files"):
            replace(_spec("kimi"), credential_files=())

    def test_the_login_marker_is_a_file_of_the_home(self, tmp_path: Path) -> None:
        marker = _spec("kimi").login_marker_path({"KIMI_CODE_HOME": str(tmp_path)})

        assert marker == (tmp_path / "config.toml", '[providers."managed:kimi-code"]')
        assert _spec("claude").login_marker_path({"HOME": str(tmp_path)}) is None
