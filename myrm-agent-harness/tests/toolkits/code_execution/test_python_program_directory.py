"""Tests for the ``cd`` statements in front of a Python program: which ones the reader takes and where they end.

The wrapper starts in the workspace root and runs no ``cd``, so a program behind one is the same program only when the
``cd`` ends in the root. The reader records the targets; ``names_workspace_root`` is the one judgement of the root.
"""

from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.code_execution.python_program import read_python_program
from myrm_agent_harness.toolkits.code_execution.saved_script import names_workspace_root

_HEREDOC = "python3 - <<'PY'\nprint(1)\nPY"
_CAT_HEREDOC = "cat > job.py <<'PY'\nprint(1)\nPY\npython3 job.py"
_PYTHON_C = "python3 -c 'print(1)'"


def _targets(command: str) -> tuple[str, ...] | None:
    program = read_python_program(command)
    return None if program is None else program.cd_targets


class TestCdTargetsAreRecorded:
    @pytest.mark.parametrize("program", [_PYTHON_C, _HEREDOC, _CAT_HEREDOC], ids=["python-c", "heredoc", "cat-heredoc"])
    def test_a_program_alone_has_no_target(self, program: str) -> None:
        assert _targets(program) == ()

    @pytest.mark.parametrize("program", [_PYTHON_C, _HEREDOC, _CAT_HEREDOC], ids=["python-c", "heredoc", "cat-heredoc"])
    @pytest.mark.parametrize(
        ("prefix", "targets"),
        [
            ("cd /ws && ", ("/ws",)),
            ("cd src && ", ("src",)),
            ("cd ../up; ", ("../up",)),
            ("cd /ws\n", ("/ws",)),
            ("cd '/my ws' && ", ("/my ws",)),
            ('cd "/my ws" && ', ("/my ws",)),
            ("cd a && cd b; cd c\n", ("a", "b", "c")),
            ("cd /ws 2>/dev/null || cd .; ", ("/ws", ".")),
            ("cd /ws&&", ("/ws",)),
        ],
    )
    def test_the_targets_come_in_the_order_the_shell_runs_them(
        self, program: str, prefix: str, targets: tuple[str, ...]
    ) -> None:
        assert _targets(prefix + program) == targets


class TestACommandThatDependsOnTheDirectoryIsNotRead:
    @pytest.mark.parametrize("program", [_PYTHON_C, _HEREDOC, _CAT_HEREDOC], ids=["python-c", "heredoc", "cat-heredoc"])
    @pytest.mark.parametrize("prefix", ["cd /ws || ", "cd a && cd /ws || ", "cd /ws 2>/dev/null || "])
    def test_a_program_behind_an_or_runs_only_when_the_cd_failed(self, program: str, prefix: str) -> None:
        """Whether the ``cd`` fails depends on the directory, which the text does not say."""
        assert read_python_program(prefix + program) is None

    @pytest.mark.parametrize(
        "target",
        ["~", "~/proj", "src*", "src?", "s[rc]", "{a,b}", "$HOME", "`pwd`", "$(pwd)", "!x", "#x", "'a'b", "a;b"],
    )
    def test_a_target_the_shell_expands_is_not_a_plain_directory(self, target: str) -> None:
        assert read_python_program(f"cd {target} && {_PYTHON_C}") is None

    @pytest.mark.parametrize(
        ("target", "directory"),
        [("'~'", "~"), ('"~"', "~"), ("'src*'", "src*"), ('"{a,b}"', "{a,b}"), ("'$HOME'", "$HOME")],
    )
    def test_a_quoted_target_is_the_literal_directory(self, target: str, directory: str) -> None:
        assert _targets(f"cd {target} && {_PYTHON_C}") == (directory,)

    @pytest.mark.parametrize(
        "command",
        [
            f"cd /ws && echo x && {_PYTHON_C}",
            f"mkdir d && cd d && {_PYTHON_C}",
            f"cd /ws && {_PYTHON_C} && echo done",
            f"cd /ws | {_PYTHON_C}",
        ],
    )
    def test_anything_else_in_front_of_the_program_leaves_the_command_to_the_shell(self, command: str) -> None:
        assert read_python_program(command) is None


class TestWhichCdTargetsEndInTheRoot:
    @pytest.fixture
    def root(self, tmp_path: Path) -> Path:
        directory = tmp_path / "root"
        (directory / "src").mkdir(parents=True)
        (tmp_path / "alias").symlink_to(directory)
        (directory / "out").symlink_to(tmp_path)
        return directory

    @pytest.mark.parametrize(
        ("command", "outside"),
        [
            (_PYTHON_C, ()),
            (f"cd . && {_PYTHON_C}", ()),
            (f"cd ./ && {_PYTHON_C}", ()),
            (f"cd /workspace && {_PYTHON_C}", ()),
            (f"cd /workspace/ && {_PYTHON_C}", ()),
            (f"cd src && {_PYTHON_C}", ("src",)),
            (f"cd /workspace/src && {_PYTHON_C}", ("/workspace/src",)),
            (f"cd .. && {_PYTHON_C}", ("..",)),
            (f"cd /tmp && {_PYTHON_C}", ("/tmp",)),
            (f"cd out && {_PYTHON_C}", ("out",)),
            (f"cd src && cd . && cd /tmp; {_PYTHON_C}", ("src", "/tmp")),
            (f"cd /workspace 2>/dev/null || cd .; {_PYTHON_C}", ()),
        ],
        ids=[
            "no-cd",
            "dot",
            "dot-slash",
            "container-root",
            "container-root-slash",
            "subdirectory",
            "container-subdirectory",
            "parent",
            "elsewhere",
            "symlink-out-of-the-root",
            "only-the-ones-that-leave-are-named",
            "root-twice",
        ],
    )
    def test_the_targets_that_leave_the_root_are_named(
        self, root: Path, command: str, outside: tuple[str, ...]
    ) -> None:
        program = read_python_program(command)
        assert program is not None
        assert program.cd_targets_outside_root(str(root)) == outside

    def test_the_root_by_any_spelling_the_shell_resolves_to_it(self, root: Path, tmp_path: Path) -> None:
        for spelling in (str(root), f"{root}/", f"{root}/src/..", str(tmp_path / "alias"), f"{tmp_path}/root/./"):
            program = read_python_program(f"cd '{spelling}' && {_PYTHON_C}")
            assert program is not None
            assert program.cd_targets_outside_root(str(root)) == ()


class TestNamesWorkspaceRoot:
    @pytest.mark.parametrize("reference", [".", "./", "./.", "/workspace", "/workspace/", "/workspace/."])
    def test_the_spellings_that_mean_the_root_whichever_it_is(self, reference: str) -> None:
        assert names_workspace_root(reference, None)
        assert names_workspace_root(reference, "")

    @pytest.mark.parametrize("reference", ["src", "..", "../", "/", "/tmp", "/workspace/src", "~", "workspace"])
    def test_no_other_spelling_is_taken_for_the_root_without_one(self, reference: str) -> None:
        assert not names_workspace_root(reference, None)

    def test_with_a_root_its_real_path_is_the_root(self, tmp_path: Path) -> None:
        (tmp_path / "src").mkdir()
        assert names_workspace_root(str(tmp_path), str(tmp_path))
        assert names_workspace_root("src/..", str(tmp_path))
        assert not names_workspace_root("src", str(tmp_path))
        assert not names_workspace_root(str(tmp_path.parent), str(tmp_path))

    def test_a_directory_that_does_not_exist_is_not_the_root(self, tmp_path: Path) -> None:
        assert not names_workspace_root("missing", str(tmp_path))

    @pytest.mark.parametrize("reference", ["a\x00b", "\ud800"], ids=["null-byte", "lone-surrogate"])
    def test_a_name_no_file_system_holds_is_not_the_root(self, tmp_path: Path, reference: str) -> None:
        assert not names_workspace_root(reference, str(tmp_path))
        assert not names_workspace_root(reference, None)
