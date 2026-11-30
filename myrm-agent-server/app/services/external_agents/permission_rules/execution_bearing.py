"""Which files a standing edit rule never covers: the ones a tool runs, or reads as instructions, without being asked.

[INPUT]
- (none: standard library only)

[OUTPUT]
- is_execution_bearing(path, root) -> bool: whether editing ``path`` (canonical, below the canonical ``root``) must still be asked

[POS]
The exclusion table of the ``edit`` rule. The permission engine lets a write to most project configuration through
(``.github/workflows``, ``.husky``, ``.npmrc``, ``.mcp.json``, a ``Makefile``), yet writing such a file is how an agent
makes the next ``git commit``, ``npm test`` or CI run do something the person never read. A person who allows "edits in
this folder" allowed edits to the project's files, not that, so these stay a question each time.
The table is a floor and not a proof: source files are run by the project's own commands, and which of those may run
unasked is the ``execute`` rule's business. What is listed is what runs *without* anyone typing a command of it.
Every hidden file or folder below the root counts, whatever its name, so a tool's configuration directory this table
has never heard of is covered too.
"""

from __future__ import annotations

import fnmatch
import os
import stat
from pathlib import PurePath
from typing import Final

# Folders whose files are loaded as code by the tools that live there.
_EXECUTED_DIRS: Final = frozenset({"node_modules", "site-packages", "venv", "__pycache__"})

# Build, task and package definitions: running the project's tool runs what they say.
_BUILD_FILES: Final = (
    "makefile gnumakefile justfile taskfile.yml taskfile.yaml rakefile build.rs noxfile.py build.gradle "
    "build.gradle.kts settings.gradle settings.gradle.kts gradlew mvnw pom.xml cmakelists.txt tox.ini setup.py "
    "setup.cfg conftest.py sitecustomize.py usercustomize.py pytest.ini pyproject.toml cargo.toml package.json "
    "lerna.json nx.json turbo.json pnpm-workspace.yaml gemfile pipfile procfile vagrantfile brewfile"
)
# Container, CI and deploy definitions.
_DEPLOY_FILES: Final = (
    "dockerfile containerfile docker-compose.yml docker-compose.yaml compose.yml compose.yaml jenkinsfile "
    "azure-pipelines.yml bitbucket-pipelines.yml appveyor.yml cloudbuild.yaml cloudbuild.yml netlify.toml "
    "vercel.json fly.toml wrangler.toml"
)
_EXECUTED_NAMES: Final = frozenset(f"{_BUILD_FILES} {_DEPLOY_FILES}".split())

_EXECUTED_PATTERNS: Final = (
    "makefile*",
    "*.mk",
    "dockerfile.*",
    "*.dockerfile",
    "docker-compose.*",
    # Scripts of every shell.
    "*.sh",
    "*.bash",
    "*.zsh",
    "*.fish",
    "*.ps1",
    "*.bat",
    "*.cmd",
    "*.command",
    # Path files the interpreter executes at startup.
    "*.pth",
    # What decides which packages get installed.
    "requirements*.txt",
    "constraints*.txt",
    # Tool configuration written as code (``vite.config.ts``, ``jest.config.js``): the tool runs it.
    "*.config.*",
    "*.conf.js",
)


def _is_executable_file(path: str) -> bool:
    """An existing file with an execute bit: a program the person may run without thinking of the edit."""
    try:
        mode = os.stat(path).st_mode
    except OSError:
        return False
    return stat.S_ISREG(mode) and bool(mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH))


def is_execution_bearing(path: str, root: str) -> bool:
    """Whether a standing edit rule must not cover ``path``.

    Both arguments are canonical (``os.path.realpath`` products). A path that does not lie below ``root`` is refused
    too, so the table never has to be told a file is inside before it can say no.
    """
    try:
        parts = PurePath(os.path.relpath(path, root)).parts
    except ValueError:
        return True
    if not parts or parts[0] == os.pardir:
        return True
    if any(part.startswith(".") for part in parts):
        return True
    names = [part.lower() for part in parts]
    if any(folder in _EXECUTED_DIRS for folder in names[:-1]):
        return True
    name = names[-1]
    if name in _EXECUTED_NAMES or any(fnmatch.fnmatchcase(name, pattern) for pattern in _EXECUTED_PATTERNS):
        return True
    return _is_executable_file(path)
