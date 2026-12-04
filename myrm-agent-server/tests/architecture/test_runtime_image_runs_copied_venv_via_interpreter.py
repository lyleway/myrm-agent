"""Architecture test: a runtime image runs the copied virtualenv only through its interpreter.

The builder stage creates the virtualenv under `/build`, so every console script in its `bin/` starts with a shebang
naming `/build/.../python`. The runtime stage copies the virtualenv to `/app/.venv`, where that interpreter path does
not exist: executing a console script there fails with `not found` (exit 127) and the image does not build.
`/app/.venv/bin/python -m <module>` carries no such shebang.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

_SERVER_ROOT = Path(__file__).resolve().parents[2]
_RUNTIME_IMAGES = (_SERVER_ROOT / "Dockerfile", _SERVER_ROOT / "docker" / "Dockerfile.official")
_VENV_EXECUTABLE = re.compile(r"/app/\.venv/bin/([\w.-]+)")


def _venv_executables_run_at_build(dockerfile: Path) -> list[str]:
    """Names of the `/app/.venv/bin` executables that a RUN instruction of the last stage invokes."""
    instructions = dockerfile.read_text().replace("\\\n", " ").splitlines()
    last_stage = max(index for index, line in enumerate(instructions) if line.upper().startswith("FROM "))
    return [
        name for line in instructions[last_stage:] if line.upper().startswith("RUN ") for name in _VENV_EXECUTABLE.findall(line)
    ]


@pytest.mark.parametrize("dockerfile", _RUNTIME_IMAGES, ids=lambda path: path.name)
def test_runtime_stage_runs_the_copied_venv_only_through_its_interpreter(dockerfile: Path) -> None:
    scripts = [name for name in _venv_executables_run_at_build(dockerfile) if not name.startswith("python")]

    assert not scripts, (
        f"{dockerfile.name} runs console scripts {scripts} of the copied venv; use `/app/.venv/bin/python -m <module>`"
    )
