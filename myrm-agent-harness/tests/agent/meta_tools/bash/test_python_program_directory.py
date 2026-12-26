"""A Python program the bash tool reads out of a command never runs in a directory the command did not pick.

The Python wrapper starts in the workspace root and drops every word around the program, so a ``cd`` into a
subdirectory would move only a shell's program. The real bash tool on a real local executor shows where the program
ends up: the wrapper takes it when the command leaves it in the root, the tool refuses it when a ``cd`` leaves the
root, and a shell runs everything else as written.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from myrm_agent_harness.utils.errors import ToolError
from tests.agent.meta_tools.bash.real_stack import RealBashStack

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell semantics")

_PRINT_CWD_NAME = "import os\nprint('CWD=' + os.path.basename(os.getcwd()))"
_WRITE_FILE = "open('o.txt', 'w').write('x')"


@pytest.fixture
def subdirectory(shared_real_stack: RealBashStack) -> Path:
    """An empty ``sub`` directory below the workspace root, with no ``o.txt`` anywhere."""
    directory = shared_real_stack.workspace / "sub"
    directory.mkdir(exist_ok=True)
    for stale in (shared_real_stack.workspace / "o.txt", directory / "o.txt", directory / "job.py"):
        stale.unlink(missing_ok=True)
    return directory


@pytest.mark.parametrize("target", ["/workspace", "."])
async def test_a_program_after_a_cd_to_the_root_runs_in_the_root(shared_real_stack: RealBashStack, target: str) -> None:
    out = await shared_real_stack.run(f"cd {target} && python3 - <<'PY'\n{_PRINT_CWD_NAME}\nPY")

    assert f"CWD={shared_real_stack.workspace.name}" in out


@pytest.mark.parametrize(
    "command",
    [
        f'cd sub && python3 -c "{_WRITE_FILE}"',
        f"cd sub && python3 - <<'PY'\n{_WRITE_FILE}\nPY",
        f"cd sub && cat > job.py <<'PY'\n{_WRITE_FILE}\nPY\npython3 job.py",
        f'```bash\ncd sub && python3 -c "{_WRITE_FILE}"\n```',
    ],
    ids=["python-c", "heredoc", "cat-heredoc", "fenced"],
)
async def test_a_program_after_a_cd_into_a_subdirectory_is_refused_not_run_in_the_root(
    shared_real_stack: RealBashStack, subdirectory: Path, command: str
) -> None:
    with pytest.raises(ToolError, match=r"cannot run after `cd sub`"):
        await shared_real_stack.run(command)

    assert not (shared_real_stack.workspace / "o.txt").exists()
    assert not (subdirectory / "o.txt").exists()


async def test_the_way_out_the_refusal_names_runs_in_the_directory(
    shared_real_stack: RealBashStack, subdirectory: Path
) -> None:
    """``cd <dir> && python3 <file>.py`` is a shell command, and the shell enters the directory."""
    (subdirectory / "job.py").write_text(_WRITE_FILE, encoding="utf-8")

    await shared_real_stack.run("cd sub && python3 job.py")

    assert (subdirectory / "o.txt").read_text(encoding="utf-8") == "x"
    assert not (shared_real_stack.workspace / "o.txt").exists()


async def test_the_other_way_out_the_refusal_names_moves_the_program_itself(
    shared_real_stack: RealBashStack, subdirectory: Path
) -> None:
    """``os.chdir(<dir>)`` in the program is the way out without a file: the wrapper lets it move the program."""
    await shared_real_stack.run(f"python3 - <<'PY'\nimport os\nos.chdir('sub')\n{_WRITE_FILE}\nPY")

    assert (subdirectory / "o.txt").read_text(encoding="utf-8") == "x"
    assert not (shared_real_stack.workspace / "o.txt").exists()


async def test_a_background_job_behind_a_cd_is_read_by_a_shell_and_runs_in_the_directory(
    shared_real_stack: RealBashStack, subdirectory: Path
) -> None:
    """A background spawn is never read as a program: the shell enters the directory and the tool refuses nothing.

    A background ``python3 -c`` is refused, since no wrapper runs it, so the job starts a script file instead.
    """
    (subdirectory / "job.py").write_text(_WRITE_FILE, encoding="utf-8")
    job = await shared_real_stack.run_background("cd sub && python3 job.py")

    assert job.exit_code == 0
    assert (subdirectory / "o.txt").read_text(encoding="utf-8") == "x"
    assert not (shared_real_stack.workspace / "o.txt").exists()


async def test_a_program_that_follows_an_or_runs_only_when_the_cd_failed(shared_real_stack: RealBashStack) -> None:
    """``cd . || program`` never reaches the program in a shell, so the tool must not run it either."""
    out = await shared_real_stack.run("cd . || python3 - <<'PY'\nprint('RAN-THE-PROGRAM')\nPY")

    assert "RAN-THE-PROGRAM" not in out
