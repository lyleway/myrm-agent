"""Which files a standing edit rule never covers: what a tool runs, or reads as instructions, without being asked."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.services.external_agents.permission_rules.execution_bearing import is_execution_bearing

# Written to the project, yet each one makes the next commit, CI run, editor start or install do what nobody read.
_EXECUTION_BEARING = [
    ".github/workflows/ci.yml",
    ".husky/pre-commit",
    ".pre-commit-config.yaml",
    ".npmrc",
    ".vscode/tasks.json",
    ".vscode/settings.json",
    ".vscode/launch.json",
    ".claude/settings.json",
    ".mcp.json",
    ".gitmodules",
    ".gitattributes",
    ".devcontainer/devcontainer.json",
    ".cursor/mcp.json",
    ".git/hooks/pre-commit",
    ".envrc",
    "sub/.hidden/anything.txt",
    "Makefile",
    "sub/makefile.dev",
    "rules.mk",
    "justfile",
    "package.json",
    "pyproject.toml",
    "setup.py",
    "conftest.py",
    "sitecustomize.py",
    "Dockerfile",
    "Dockerfile.dev",
    "api.dockerfile",
    "docker-compose.override.yml",
    "scripts/deploy.sh",
    "scripts/run.ps1",
    "requirements-dev.txt",
    "vite.config.ts",
    "jest.config.js",
    "node_modules/pkg/index.js",
    "lib/python3.13/site-packages/x.pth",
    "env/lib/site-packages/pkg/mod.py",
    "SCRIPTS/BUILD.SH",
    "MAKEFILE",
]

_ORDINARY = [
    "src/app.py",
    "src/components/Button.tsx",
    "README.md",
    "docs/guide.md",
    "tests/test_app.py",
    "notes.txt",
    "data/rows.csv",
    "src/package/__init__.py",
    "src/node_modules_notes.md",
]


@pytest.fixture
def root(tmp_path: Path) -> str:
    return os.path.realpath(tmp_path)


@pytest.mark.parametrize("relative", _EXECUTION_BEARING)
def test_what_a_tool_runs_unasked_is_never_covered(root: str, relative: str) -> None:
    assert is_execution_bearing(os.path.join(root, relative), root)


@pytest.mark.parametrize("relative", _ORDINARY)
def test_ordinary_project_files_are_covered(root: str, relative: str) -> None:
    assert not is_execution_bearing(os.path.join(root, relative), root)


def test_a_file_with_an_execute_bit_is_a_program_and_is_never_covered(root: str) -> None:
    program = Path(root, "tool")
    program.write_text("#!/bin/sh\necho hi\n", encoding="utf-8")
    program.chmod(0o755)
    plain = Path(root, "tool.txt")
    plain.write_text("text\n", encoding="utf-8")

    assert is_execution_bearing(str(program), root)
    assert not is_execution_bearing(str(plain), root)


def test_a_file_that_does_not_exist_yet_is_judged_by_its_name(root: str) -> None:
    assert not is_execution_bearing(os.path.join(root, "src", "new_module.py"), root)
    assert is_execution_bearing(os.path.join(root, "src", "new_build.sh"), root)


@pytest.mark.parametrize("path", ["{root}", "{root}/../elsewhere/file.txt", "/etc/hosts"])
def test_a_path_that_is_not_below_the_root_is_refused_too(root: str, path: str) -> None:
    assert is_execution_bearing(path.format(root=root), root)
