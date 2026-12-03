"""技能安装器 Protocol

[INPUT]
- (none)

[OUTPUT]
- SourceRevision: class — where an installed skill's files came from (repository, commit, branch or tag, directory)
- InstalledSkillFiles: class — Installed Skill Files
- SkillInstaller: class — Skill Installer

[POS]
Provides SourceRevision, InstalledSkillFiles, SkillInstaller.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class SourceRevision:
    """Where a downloaded skill came from: enough to fetch the same files again."""

    repository: str
    commit: str | None
    """Resolved commit SHA; ``None`` when git could not report one."""
    ref: str | None
    """The branch, tag or commit the caller asked for; ``None`` for the repository's default branch."""
    subdirectory: str
    """Posix path of the skill directory inside the repository (``""`` for the repository root)."""
    excluded: tuple[str, ...] = ()
    """Paths of the skill directory that were left out, so the installed files are not the whole upstream folder."""


@dataclass(frozen=True)
class InstalledSkillFiles:
    """安装后的技能文件集合"""

    name: str
    description: str
    files: dict[str, bytes]
    revision: SourceRevision | None = None
    """Set by installers that know the exact revision they downloaded (git)."""


@runtime_checkable
class SkillInstaller(Protocol):
    """技能安装器协议

    负责从外部源下载技能文件。
    不负责最终存储（由 SkillMarketService 决定存储位置）。
    """

    async def download(self, install_url: str, subdirectory: str | None = None) -> InstalledSkillFiles:
        """下载技能文件

        Args:
            install_url: 安装 URL（git URL 或 ZIP URL）
            subdirectory: 技能所在子目录（如 'skills/react-optimizer'）

        Returns:
            技能文件集合

        Raises:
            ValueError: 下载失败或 SKILL.md 缺失
        """
        ...
