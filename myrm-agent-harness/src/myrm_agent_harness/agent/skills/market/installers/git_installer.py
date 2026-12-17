"""Git 技能安装器

通过 git clone --depth 1（或按完整提交 SHA 浅拉取）下载技能仓库，提取 SKILL.md 和相关文件，并报告下载到的确切
提交。主机上没有 git 可执行文件时，按 SHA 钉住的公开 github.com 仓库改取该提交的归档。克隆出来的一切都不可信：
技能目录必须落在克隆之内；符号链接只有在真实目标仍在克隆之内时才会被跟随；文件大小在读入内存之前就按安装时同一套
限额检查。请求指向哪个技能由 skill_locator 严格决定，不做猜测。

[INPUT]
- core.security.path::safe_join_path (POS: real-path containment of the clone)
- agent.skills.market.installers.github_archive::fetch_commit_files (POS: the files of one commit of a public GitHub repository, downloaded without git)
- core.security.safe_git::HARDENED_GIT_ENV, GitHardeningError, hardened_git_argv_async (POS: the argv of the one command that writes the clone's work tree)
- agent.skills.market.sanitizer::SKILL_MD_FILE, check_size_budget, is_blocked_file (POS: the same file filter and size limits the install step applies)
- agent.skills.market.installers.skill_locator::find_skill_file, locate_skills, select_skill, require_single_skill, escapes_clone, parse_skill_md_metadata (POS: which skill of a clone a request names)

[OUTPUT]
- GitInstaller: class — Git Installer
- GitUnavailableError: ValueError raised when no git executable could be started

[POS]
Provides GitInstaller.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path

from myrm_agent_harness.core.security.path import safe_join_path
from myrm_agent_harness.core.security.safe_git import HARDENED_GIT_ENV, GitHardeningError, hardened_git_argv_async

from ..sanitizer import SKILL_MD_FILE, check_size_budget, is_blocked_file
from .base import InstalledSkillFiles, SourceRevision
from .github_archive import fetch_commit_files
from .skill_locator import (
    escapes_clone,
    find_skill_file,
    locate_skills,
    parse_skill_md_metadata,
    require_single_skill,
    select_skill,
)

logger = logging.getLogger(__name__)

GIT_CLONE_TIMEOUT = 60
_EXCLUDED_DIR_NAMES = frozenset({"__pycache__", "node_modules"})
_COMMIT_SHA = re.compile(r"[0-9a-fA-F]{40}")


class GitUnavailableError(ValueError):
    """No git executable could be started: git is not installed, or is not executable."""


async def _run_git(argv: Sequence[str], *, action: str, subject: str) -> str:
    """Run one git command given as a full argv (``git`` first); ``action`` and ``subject`` word the error
    (``Git clone failed: ...``).

    ``HARDENED_GIT_ENV`` (``GIT_TERMINAL_PROMPT=0``) makes a private or missing repository fail at once instead of
    waiting for a password nobody can type.

    Raises:
        GitUnavailableError: git could not be started (not installed or not executable).
        ValueError: git failed, or did not finish within ``GIT_CLONE_TIMEOUT`` seconds.
    """
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env={**os.environ, **HARDENED_GIT_ENV},
        )
    except OSError as error:
        # A ValueError ends the install as a failed result the user can read; an OSError would surface as a server error.
        raise GitUnavailableError(
            f"Git {action} failed: the git executable could not be started ({error.strerror or error}); "
            "install git and make sure it is on PATH"
        ) from None
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=GIT_CLONE_TIMEOUT)
    except TimeoutError:
        proc.kill()
        raise ValueError(f"Git {action} timed out after {GIT_CLONE_TIMEOUT}s: {subject}") from None

    if proc.returncode != 0:
        error_msg = stderr.decode("utf-8", errors="replace").strip() if stderr else "unknown error"
        raise ValueError(f"Git {action} failed: {error_msg}")
    return stdout.decode("utf-8", errors="replace") if stdout else ""


def _write_tree(root: Path, files: Mapping[str, bytes]) -> None:
    """Write an extracted archive below ``root``.

    Raises:
        ValueError: a path would leave ``root``, or the archive cannot be laid out as a tree (a name used both as a
            file and as a directory); both are the archive's fault, so they end the install as a readable failure.
    """
    for relative, content in files.items():
        path = safe_join_path(root, relative)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        except OSError as error:
            raise ValueError(f"GitHub archive cannot be unpacked at {relative}: {error.strerror or error}") from error


def _reject_option_like(url: str) -> None:
    # The URL comes from a remote registry response: a leading "-" would be read as a git option.
    if url.startswith("-"):
        raise ValueError(f"Git clone URL must not start with '-': {url}")


class GitInstaller:
    """Git 技能安装器

    浅克隆仓库 → 定位 SKILL.md → 收集文件 → 清理临时目录。
    """

    async def download(
        self,
        install_url: str,
        subdirectory: str | None = None,
        ref: str | None = None,
        exclude: Sequence[str] = (),
    ) -> InstalledSkillFiles:
        """Download a skill from a git repository.

        Args:
            install_url: Git clone URL
            subdirectory: A skill's path in the repo, or its name; ``None`` for the repo's only skill
            ref: Optional branch or tag, or a full 40-character commit SHA to pin the download to; where no git
                executable exists, a pinned commit of a public github.com repository comes as an archive instead
            exclude: Paths inside the skill directory to leave out (a directory takes everything below it);
                the skill file itself is never left out, and the size limits count only what is kept

        Raises:
            ValueError: the download failed (git is missing — ``GitUnavailableError`` — or failed, or the archive
                could not be fetched or verified), the skill directory leaves the repo, or no single skill matches
                (``SkillSelectionError`` lists what the repo holds).
        """
        tmp_dir = Path(tempfile.mkdtemp(prefix="skill_git_"))
        try:
            commit: str | None
            if ref is not None and _COMMIT_SHA.fullmatch(ref):
                commit = await self._fetch_commit(install_url, tmp_dir, ref.lower())
            else:
                await self._git_clone(install_url, tmp_dir, ref=ref)
                commit = await self._head_commit(tmp_dir)
            # Directory scans and file reads block; keep them off the event loop.
            return await asyncio.to_thread(self._extract, tmp_dir, subdirectory, install_url, ref, commit, exclude)
        finally:
            await asyncio.to_thread(shutil.rmtree, tmp_dir, ignore_errors=True)

    def _extract(
        self,
        repo_root: Path,
        subdirectory: str | None,
        url: str,
        ref: str | None,
        commit: str | None,
        exclude: Sequence[str],
    ) -> InstalledSkillFiles:
        skill_dir = self._resolve_skill_dir(repo_root, subdirectory)
        collected = self._collect_skill_files(skill_dir, repo_root, exclude)
        relative = Path(os.path.relpath(skill_dir, repo_root)).as_posix()
        revision = SourceRevision(
            repository=url,
            commit=commit,
            ref=ref,
            subdirectory="" if relative == "." else relative,
            excluded=tuple(exclude),
        )
        return replace(collected, revision=revision)

    @staticmethod
    def _resolve_skill_dir(repo_root: Path, subdirectory: str | None) -> Path:
        """Resolve the skill directory a request names inside a cloned repo, without guessing.

        Order: the exact path when it holds a skill → the only skill below it when it is a plain directory →
        a case-insensitive selection by path or name over every skill of the repo. A request that matches
        nothing, or several skills, raises instead of installing a neighbour.

        Raises:
            ValueError: ``subdirectory`` leaves the repository (``..``, an absolute path, or a symlink
                pointing outside), so its files must not be installed; or no single skill matches.
        """
        if not subdirectory:
            if find_skill_file(repo_root, repo_root) is not None:
                return repo_root
            return require_single_skill(locate_skills(repo_root)).directory

        exact = safe_join_path(repo_root, subdirectory)
        if find_skill_file(exact, repo_root) is not None:
            return exact
        if exact.is_dir():
            inside = locate_skills(repo_root, exact)
            if inside:
                return require_single_skill(inside).directory
        return select_skill(locate_skills(repo_root), subdirectory).directory

    async def _git_clone(self, url: str, target: Path, *, ref: str | None = None) -> None:
        _reject_option_like(url)
        argv = ["git", "clone", "--depth", "1", "--single-branch"]
        if ref:
            argv.extend(["--branch", ref])
        argv.extend(["--", url, str(target)])
        await _run_git(argv, action="clone", subject=url)

    async def _fetch_commit(self, url: str, target: Path, commit: str) -> str:
        """Put exactly ``commit`` (a full SHA) into ``target`` and return it.

        Git fetches it. Where no git executable exists, a public github.com repository comes as the commit's archive
        instead; for any other repository, or one GitHub does not serve publicly, the missing git is the answer.

        Raises:
            GitUnavailableError: no git executable, and no archive to take its place.
            ValueError: git failed (see ``_git_fetch_commit``), or the archive could not be fetched or verified.
        """
        try:
            return await self._git_fetch_commit(url, target, commit)
        except GitUnavailableError:
            files = await fetch_commit_files(url, commit)
            if files is None:
                raise
            await asyncio.to_thread(_write_tree, target, files)
            return commit

    async def _git_fetch_commit(self, url: str, target: Path, commit: str) -> str:
        """Fetch exactly ``commit`` (a full SHA, which ``clone --branch`` cannot take) into ``target``.

        Returns the checked-out commit, verified equal to the one asked for.

        Raises:
            ValueError: git failed, or refused to write into ``target`` (see ``GitHardeningError``).
        """
        _reject_option_like(url)
        await _run_git(["git", "init", "--quiet", str(target)], action="init", subject=url)
        await _run_git(
            ["git", "-C", str(target), "fetch", "--depth", "1", "--no-tags", "--quiet", "--", url, commit],
            action="fetch",
            subject=url,
        )
        # The checkout writes the work tree of a repository whose content is untrusted, so it takes the hardened argv
        # that switches off every program git could pick up from configuration, as every tree-writing command does.
        try:
            checkout = await hardened_git_argv_async(("checkout", "--quiet", "--detach", "FETCH_HEAD"), repo_dir=target)
        except GitHardeningError as error:
            raise ValueError(f"Git checkout refused: {error}") from error
        await _run_git(checkout, action="checkout", subject=url)
        head = await self._head_commit(target)
        if head != commit:
            raise ValueError(f"Git fetch returned commit {head}, not the requested {commit}")
        return head

    async def _head_commit(self, repo: Path) -> str | None:
        """The commit ``repo`` is at; ``None`` when git cannot say, which never blocks an install."""
        try:
            head = (
                (await _run_git(["git", "-C", str(repo), "rev-parse", "HEAD"], action="rev-parse", subject=str(repo)))
                .strip()
                .lower()
            )
        except ValueError:
            return None
        return head if _COMMIT_SHA.fullmatch(head) else None

    def _collect_skill_files(
        self, skill_dir: Path, boundary: Path | None = None, exclude: Sequence[str] = ()
    ) -> InstalledSkillFiles:
        """Read the skill's files; ``boundary`` is the clone root (default: ``skill_dir``).

        The skill file is stored as ``SKILL.md`` whatever letter case the repository gave it. Files under
        ``exclude`` are skipped before they are read, so they neither count against the size limits nor reach
        the security scan.

        Raises:
            ValueError: no skill file in ``skill_dir``, or a file or the total crosses the install size limits.
        """
        clone_root = skill_dir if boundary is None else boundary
        skill_file = find_skill_file(skill_dir, clone_root)
        if skill_file is None:
            raise ValueError("SKILL.md not found in the skill directory")

        is_excluded = _exclusion_test(exclude)
        files: dict[str, bytes] = {}
        total_size = 0

        for item in _walk_skill_dir(skill_dir, clone_root):
            rel_path = str(item.relative_to(skill_dir))
            if item == skill_file:
                rel_path = SKILL_MD_FILE
            elif item.parent == skill_dir and item.name.casefold() == SKILL_MD_FILE.casefold():
                continue  # the other-case twin of the skill file that was chosen
            elif is_excluded(rel_path.replace("\\", "/")):
                continue
            if is_blocked_file(rel_path):
                continue
            try:
                total_size = check_size_budget(rel_path, item.stat().st_size, total_size)
                files[rel_path] = item.read_bytes()
            except OSError as e:
                logger.warning(f"Failed to read {item}: {e}")

        name, description = skill_dir.name, ""
        if SKILL_MD_FILE in files:
            name, description = parse_skill_md_metadata(files[SKILL_MD_FILE])

        return InstalledSkillFiles(name=name, description=description, files=files)


def _exclusion_test(exclude: Sequence[str]) -> Callable[[str], bool]:
    """A test for posix paths relative to the skill directory that ``exclude`` leaves out.

    An entry names a file or a directory; a directory takes everything below it.
    """
    entries = tuple(entry for entry in (raw.strip("/") for raw in exclude) if entry)
    prefixes = tuple(f"{entry}/" for entry in entries)
    return lambda path: path in entries or path.startswith(prefixes)


def _walk_skill_dir(skill_dir: Path, boundary: Path | None = None) -> list[Path]:
    """收集技能目录中的所有文件（排除隐藏文件和常见垃圾目录）

    只看技能目录之内的名称：技能目录自身的祖先（如以点开头的临时目录）不参与排除，
    被排除的目录不会进入。符号链接目录不进入；符号链接文件只有在真实目标位于
    ``boundary``（默认技能目录自身）之内时才收集，其余跳过。无法检查的条目（如符号链接环）
    只跳过它自己，不影响同一目录里的其它文件。
    """
    clone_root = skill_dir if boundary is None else boundary
    files: list[Path] = []
    pending = [skill_dir]

    while pending:
        current = pending.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    if entry.name.startswith(".") or entry.name in _EXCLUDED_DIR_NAMES:
                        continue
                    try:
                        if entry.is_symlink() and escapes_clone(entry.path, clone_root):
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            pending.append(Path(entry.path))
                        elif entry.is_file():
                            files.append(Path(entry.path))
                    except OSError as e:
                        logger.warning(f"Skipping {entry.path}: {e}")
        except OSError as e:
            logger.warning(f"Cannot read directory {current}: {e}")

    return files
