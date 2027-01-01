"""The path whitelist of a bash command judges where each word lands, not how it was typed.

The home directory is no zone of a command, so every spelling that ends up in it is refused: a redirection glued to its
word, a quoted ``$HOME``, a brace list, a ``cd`` without a directory, a script handed to a shell. The same spellings
inside quotes that keep them literal name a file of the working directory and stay allowed.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from pathlib import Path
from typing import NamedTuple

import pytest

from myrm_agent_harness.toolkits.code_execution import create_executor
from myrm_agent_harness.toolkits.code_execution.executors.local.executor import LocalExecutor
from myrm_agent_harness.toolkits.code_execution.executors.models import ExecutionContext
from myrm_agent_harness.toolkits.code_execution.security import validator as validator_module
from myrm_agent_harness.toolkits.code_execution.security.path_zones import (
    get_allowed_paths,
    is_in_a_zone,
)
from myrm_agent_harness.toolkits.code_execution.security.validator import (
    _is_path_allowed,
    validate_command,
    validate_path,
)

pytestmark = pytest.mark.skipif(os.name != "posix", reason="home spellings and quoting follow bash")


class Places(NamedTuple):
    workspace: Path
    home: Path


@pytest.fixture
def places(outside_tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Places:
    """A workspace and a home directory, both outside ``/tmp``, which the validator always allows."""
    workspace, home = outside_tmp_path / "ws", outside_tmp_path / "home"
    workspace.mkdir()
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    return Places(workspace, home)


# Each lands in the home directory, however it is typed.
_HOME_WORDS = [
    "cat ~/x",
    "cat<~/x",
    "cat <~/x",
    "echo hi>~/x",
    "echo hi >>~/x",
    "dd if=~/x of=out",
    "dd if=x of=~/out",
    'cat "$HOME"/x',
    "cat ${HOME}/x",
    'cat "${HOME}"/x',
    'cat "${HOME}/x"',
    "cat {~,src}/x",
    "cat ~/{a,b}",
    "export P=~/x",
]
_CD_HOME = ["cd; cat x", "cd && cat x", "cd -P; cat x", "pushd", "builtin cd; cat x"]
# A script handed to a shell is a command line of its own, wherever the shell stands.
_SCRIPTS = [
    "bash -c 'cat ~/x'",
    "bash -o pipefail -c 'cat ~/x'",
    "bash -c -l 'cat ~/x'",
    "sh -c 'cd; cat x'",
    "eval 'cat ~/x'",
    "eval cat ~/x",
    "bash <<EOF\ncat ~/x\nEOF\n",
    "trap 'cat ~/x' EXIT",
    "bash -c \"bash -c 'cat ~/x'\"",
    "cat $(echo ~/x)",
    "echo $(cat ~/x)",
]


@pytest.fixture
def path_stage_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """Silence the threat analyzer, which refuses ``$(`` and ``${`` on its own, so a verdict is the path stage's."""
    monkeypatch.setattr(validator_module, "_analyze_shell_threats", lambda _command: [])


@pytest.mark.usefixtures("path_stage_only")
class TestPathStageRefusesWhatLandsInTheHomeDirectory:
    @pytest.mark.parametrize("command", [*_HOME_WORDS, *_CD_HOME, *_SCRIPTS])
    def test_a_word_that_lands_in_the_home_directory_is_refused(self, command: str, places: Places) -> None:
        result = validate_command(command, workspace_path=places.workspace)

        assert not result.is_safe
        assert "Access denied" in (result.reason or "")

    def test_a_word_with_too_many_brace_results_is_refused_as_unreadable(self, places: Places) -> None:
        result = validate_command("cat " + "{,}" * 8 + "~/x", workspace_path=places.workspace)

        assert not result.is_safe
        assert result.blocked_item == "path expansion limit"

    def test_the_check_can_be_switched_off_as_before(self, places: Places) -> None:
        assert validate_command("cat<~/x", workspace_path=places.workspace, check_paths=False).is_safe


class TestWholeValidatorRefusesThem:
    @pytest.mark.parametrize("command", [*_HOME_WORDS, *_CD_HOME, *_SCRIPTS])
    def test_every_spelling_is_refused_by_some_layer(self, command: str, places: Places) -> None:
        assert not validate_command(command, workspace_path=places.workspace).is_safe

    @pytest.mark.parametrize(
        "command",
        [
            "cat '~/x'",
            'cat "~/x"',
            "cat '$HOME/x'",
            r"cat \~/x",
            "cat '{~,/tmp}/x'",
            "echo hello > out.txt",
            "cat src/x",
            "cd src",
            "cd /tmp",
            "cd -",
            "cd -- src",
            "cat /tmp/x",
            "ls",
        ],
    )
    def test_a_quoted_spelling_or_a_word_inside_a_zone_stays_allowed(self, command: str, places: Places) -> None:
        assert validate_command(command, workspace_path=places.workspace).is_safe


class TestWhereAGlobAndADotDotLand:
    @pytest.mark.parametrize("path", ["/*", "/", "//", "/e*", "/etc/*", "/*/passwd"])
    def test_a_glob_in_front_of_the_root_or_a_system_directory_is_refused(self, path: str, places: Places) -> None:
        assert not _is_path_allowed(path, get_allowed_paths(workspace_path=places.workspace))

    @pytest.mark.parametrize("path", ["*.py", "src/*", "/tmp/bgate_no_such_entry_*/b"])
    def test_a_glob_that_matches_nothing_outside_the_zones_is_allowed(self, path: str, places: Places) -> None:
        assert _is_path_allowed(path, get_allowed_paths(workspace_path=places.workspace))

    def test_dot_dot_is_resolved_from_the_workspace_not_from_the_process(
        self, places: Places, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(places.workspace.parent)
        allowed = get_allowed_paths(workspace_path=places.workspace)

        assert _is_path_allowed("sub/..", allowed, places.workspace)
        assert _is_path_allowed("../ws", allowed, places.workspace)
        assert not _is_path_allowed("..", allowed, places.workspace)
        assert not _is_path_allowed("../home", allowed, places.workspace)
        assert not _is_path_allowed("../*", allowed, places.workspace)

    def test_validate_command_uses_the_workspace_as_the_base(
        self, places: Places, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(places.workspace.parent)

        assert validate_command("ls sub/..", workspace_path=places.workspace).is_safe
        assert not validate_command("ls ../home", workspace_path=places.workspace).is_safe


class TestQuotesDoNotChangeWhereAnAbsolutePathLands:
    @pytest.mark.parametrize(
        "command",
        [
            "cat /etc/passwd",
            'cat "/etc/passwd"',
            "cat '/etc/passwd'",
            # A program's own pattern cannot be told from a path, so it is read as one.
            "grep -rn '/api/x' src",
            "sed -n '/x/p' notes.txt",
            "tr '/' '_' < notes.txt",
            "echo hi 2>/dev/stderr",
        ],
    )
    def test_an_absolute_word_is_refused_whether_or_not_it_is_quoted(self, command: str, places: Places) -> None:
        assert not validate_command(command, workspace_path=places.workspace).is_safe

    @pytest.mark.parametrize(
        "command",
        ["sed -n '\\/x/p' notes.txt", 'grep -rn "api/x" src', "tr '\\057' '_' < notes.txt", "echo hi >/dev/null"],
    )
    def test_the_spellings_that_do_not_start_with_a_slash_stay_allowed(self, command: str, places: Places) -> None:
        assert validate_command(command, workspace_path=places.workspace).is_safe


class TestANameOfTheValidatingProcessIsJudgedByTheName:
    """``/dev/stderr`` is ``/proc/self/fd/2``, so resolving it follows the descriptors of the process that validates.

    A test run that captures stderr points descriptor 2 at a file in ``/tmp``, a zone. The verdict is about the name
    the command uses, so it must not depend on how that process was started.
    """

    @pytest.mark.parametrize(
        "name", ["/dev/stderr", "/dev/stdout", "/dev/fd/2", "/proc/self/fd/2", "/proc/self/cwd/x", "/dev/../dev/stderr"]
    )
    def test_a_name_that_resolves_out_of_dev_or_proc_is_inside_no_zone(self, name: str, places: Places) -> None:
        assert not is_in_a_zone(places.workspace / "captured", Path(name), [places.workspace])

    def test_a_name_that_stays_under_its_root_is_judged_by_where_it_lies(self) -> None:
        zone = Path("/dev/zone")

        assert is_in_a_zone(zone / "x", zone / "x", [zone])
        assert not is_in_a_zone(Path("/dev/fd/2"), Path("/dev/stderr"), [Path("/tmp")])

    @pytest.mark.parametrize("name", ["/dev/stderr", "/dev/fd/2"])
    def test_every_entry_point_refuses_a_descriptor_that_points_into_a_zone(
        self, name: str, places: Places, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = places.workspace / "captured"
        real_resolve = Path.resolve

        def descriptor_in_a_zone(self: Path, strict: bool = False) -> Path:
            return captured if os.path.normpath(self) == name else real_resolve(self, strict=strict)

        monkeypatch.setattr(Path, "resolve", descriptor_in_a_zone)
        allowed = get_allowed_paths(workspace_path=places.workspace)

        assert not validate_command(f"echo hi 2>{name}", workspace_path=places.workspace).is_safe
        assert not _is_path_allowed(name, allowed)
        assert not _is_path_allowed("../" * 40 + name.lstrip("/"), allowed, places.workspace)
        assert not validate_path(name, allowed_dirs=[places.workspace]).is_safe


class TestWorkspaceBelowTheHomeDirectory:
    def test_a_home_spelling_is_judged_by_where_it_lands_in_the_workspace_or_beside_it(
        self, outside_tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        home = outside_tmp_path / "home"
        workspace = home / "proj" / "ws"
        workspace.mkdir(parents=True)
        monkeypatch.setenv("HOME", str(home))

        assert validate_command("cat ~/proj/ws/a.txt", workspace_path=workspace).is_safe
        assert not validate_command("cat ~/other/a.txt", workspace_path=workspace).is_safe


@pytest.fixture
async def executor(places: Places) -> AsyncIterator[LocalExecutor]:
    local = create_executor()
    assert isinstance(local, LocalExecutor)
    local.bind_workspace(str(places.workspace))
    yield local
    await local.close()


class TestExecutorRefusesBeforeRunning:
    @pytest.mark.parametrize(
        "command",
        [
            "echo pwned>~/created.txt",
            "cd; echo pwned > created.txt",
            "bash -o pipefail -c 'echo pwned > ~/created.txt'",
            'echo pwned > "$HOME"/created.txt',
        ],
    )
    async def test_a_command_that_lands_in_the_home_directory_never_runs(
        self, executor: LocalExecutor, places: Places, command: str
    ) -> None:
        context = ExecutionContext(
            code=command,
            work_dir=str(places.workspace),
            workspace_root=str(places.workspace),
            session_id="chat_home_spellings",
            timeout=30,
        )

        result = await executor.execute_bash(context)

        assert not result.success
        assert result.error_category == "permission_denied"
        assert not (places.home / "created.txt").exists()


class TestARelativeNameIsPlacedWhereTheShellOpensIt:
    """A name spelled relatively is opened through the same symlinks as the absolute name it stands for."""

    @pytest.fixture
    def links(self, places: Places) -> Places:
        """The workspace holds ``link`` and ``secret.txt``, both pointing outside every zone, and ``alias`` inside."""
        outside = places.home.parent / "outside"
        outside.mkdir()
        (outside / "victim.txt").write_text("secret", encoding="utf-8")
        (places.workspace / "src").mkdir()
        os.symlink(outside, places.workspace / "link")
        os.symlink(outside / "victim.txt", places.workspace / "secret.txt")
        os.symlink(places.workspace / "src", places.workspace / "alias")
        return places

    @pytest.mark.parametrize(
        "command",
        [
            "rm -rf link/*",
            "rm -rf ./link/*",
            "rm -rf link/",
            "rm -rf link/victim.txt",
            "cat link/victim.txt",
            "echo hi > link/new.txt",
            "cat secret.txt",
            "cat *.txt",
            "cat sec*",
            "cd link && cat victim.txt",
        ],
    )
    def test_a_relative_name_that_reaches_outside_the_workspace_is_refused(self, command: str, links: Places) -> None:
        assert not validate_command(command, workspace_path=links.workspace).is_safe

    @pytest.mark.parametrize(
        ("relative", "absolute"),
        [("rm -rf link/*", "rm -rf {ws}/link/*"), ("cat secret.txt", "cat {ws}/secret.txt")],
    )
    def test_both_spellings_of_one_target_are_refused(self, relative: str, absolute: str, links: Places) -> None:
        assert not validate_command(relative, workspace_path=links.workspace).is_safe
        assert not validate_command(absolute.format(ws=links.workspace), workspace_path=links.workspace).is_safe

    @pytest.mark.parametrize(
        "command", ["cat alias/a.txt", "rm -rf alias/*", "ls src", "echo hi > src/out.txt", "rm -rf build"]
    )
    def test_a_name_that_stays_inside_the_workspace_is_allowed(self, command: str, links: Places) -> None:
        assert validate_command(command, workspace_path=links.workspace).is_safe

    def test_a_relative_symlink_into_a_forbidden_directory_is_refused(self, places: Places) -> None:
        (places.home / ".ssh").mkdir()
        os.symlink(places.home / ".ssh", places.workspace / "keys")

        assert not validate_command("cat keys/id_rsa", workspace_path=places.workspace).is_safe


class TestAWorkspaceThatHoldsTheHomeDirectory:
    """In a workspace that is the home directory, or holds it, a deletion whose target is not known is refused."""

    @pytest.fixture
    def home_workspace(self, places: Places) -> Path:
        (places.home / "projects" / "app").mkdir(parents=True)
        os.symlink(places.home, places.home / "loop")
        return places.home

    @pytest.mark.parametrize(
        "command",
        [
            "rm -rf *",
            "rm -rf ./*",
            "rm -rf .",
            "rm -rf */",
            "rm -rf loop",
            "rm -rf loop/*",
            "find . -name '*.log' -delete",
            "find -delete",
            "find -L . -delete",
            "rm -rf $TARGET",
            "rm -rf",
            "echo ~ | xargs rm -rf",
            "printf '%s\\n' ~ | xargs -I{} rm -rf {}",
        ],
    )
    def test_a_deletion_that_may_reach_the_home_directory_is_refused(self, command: str, home_workspace: Path) -> None:
        assert not validate_command(command, workspace_path=home_workspace).is_safe

    @pytest.mark.parametrize(
        "command",
        [
            "rm -rf projects/app/build",
            "rm -rf projects",
            "rm -rf projects/*",
            "find projects -name '*.log' -delete",
            "cat projects/app/README.md",
        ],
    )
    def test_a_deletion_below_the_home_directory_is_allowed(self, command: str, home_workspace: Path) -> None:
        assert validate_command(command, workspace_path=home_workspace).is_safe

    def test_a_workspace_below_the_home_directory_keeps_its_deletions(self, home_workspace: Path) -> None:
        app = home_workspace / "projects" / "app"
        (app / "build").mkdir()

        assert validate_command("rm -rf *", workspace_path=app).is_safe
        assert validate_command("rm -rf build", workspace_path=app).is_safe
