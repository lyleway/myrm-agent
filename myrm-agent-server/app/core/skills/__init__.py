"""Skills module - 业务层技能管理

提供：
- models: Skill, UserSkillConfig 等业务数据模型
- store: 技能 CRUD 服务、用户配置
- packaging: 技能打包/解包
- providers: 技能提供者（本地文件系统）
- loader: 技能后端工厂（组装 SkillBackend）
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.core.skills.loader import create_skill_backend
    from app.core.skills.models import DEFAULT_LOCAL_SKILL_PATHS, Skill, SkillType, UserSkillConfig
    from app.core.skills.packaging import SkillPackagingService, skill_packaging_service
    from app.core.skills.providers.local import LocalSkillsProvider, get_local_skills_provider, is_sandbox_mode
    from app.core.skills.store.service import SKILL_MD_FILE, SKILL_NAME_PATTERN, SkillsService, skills_service
    from app.core.skills.store.user_config import UserSkillConfigManager
    from app.core.skills.utils import normalize_skill_name

_EXPORTS: dict[str, tuple[str, str]] = {
    "Skill": ("app.core.skills.models", "Skill"),
    "SkillType": ("app.core.skills.models", "SkillType"),
    "UserSkillConfig": ("app.core.skills.models", "UserSkillConfig"),
    "DEFAULT_LOCAL_SKILL_PATHS": ("app.core.skills.models", "DEFAULT_LOCAL_SKILL_PATHS"),
    "SkillsService": ("app.core.skills.store.service", "SkillsService"),
    "skills_service": ("app.core.skills.store.service", "skills_service"),
    "SKILL_NAME_PATTERN": ("app.core.skills.store.service", "SKILL_NAME_PATTERN"),
    "SKILL_MD_FILE": ("app.core.skills.store.service", "SKILL_MD_FILE"),
    "UserSkillConfigManager": ("app.core.skills.store.user_config", "UserSkillConfigManager"),
    "SkillPackagingService": ("app.core.skills.packaging", "SkillPackagingService"),
    "skill_packaging_service": ("app.core.skills.packaging", "skill_packaging_service"),
    "LocalSkillsProvider": ("app.core.skills.providers.local", "LocalSkillsProvider"),
    "get_local_skills_provider": ("app.core.skills.providers.local", "get_local_skills_provider"),
    "is_sandbox_mode": ("app.core.skills.providers.local", "is_sandbox_mode"),
    "create_skill_backend": ("app.core.skills.loader", "create_skill_backend"),
    "normalize_skill_name": ("app.core.skills.utils", "normalize_skill_name"),
}

__all__ = [
    "Skill",
    "SkillType",
    "UserSkillConfig",
    "DEFAULT_LOCAL_SKILL_PATHS",
    "SkillsService",
    "skills_service",
    "SKILL_NAME_PATTERN",
    "SKILL_MD_FILE",
    "UserSkillConfigManager",
    "SkillPackagingService",
    "skill_packaging_service",
    "LocalSkillsProvider",
    "get_local_skills_provider",
    "is_sandbox_mode",
    "create_skill_backend",
    "normalize_skill_name",
]


def __getattr__(name: str) -> object:
    try:
        module_name, attr_name = _EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc

    value = getattr(import_module(module_name), attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(__all__ + [name for name in globals() if not name.startswith("_")]))
