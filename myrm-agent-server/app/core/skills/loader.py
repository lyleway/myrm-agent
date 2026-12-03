"""Skill backend factory (business layer).

[INPUT]
myrm_agent_harness.agent.security::CredentialTrack (POS: credential pool a turn draws from)
myrm_agent_harness.backends.skills::SkillBackendProtocol (POS: skill backend contract, imported as SkillBackend)
myrm_agent_harness.backends.skills::CompositeSkillBackend (POS: route-prefixed composition of skill backends)
myrm_agent_harness.backends.skills::InMemorySkillBackend (POS: in-memory skill metadata without persistence)
myrm_agent_harness.backends.skills::LocalSkillBackend (POS: skills loaded from local paths per the Claude Skills spec)
myrm_agent_harness.backends.skills::StorageSkillBackend (POS: skills loaded from any storage backend)
myrm_agent_harness.backends.skills::VersionAwareSkillBackend (POS: A/B-test and activated-snapshot routing decorator)
myrm_agent_harness.backends.skills.types::SkillMetadata, SkillTrust (POS: skill system data types)
myrm_agent_harness.backends.skills.workspace_dirs::WORKSPACE_SKILL_DIRS (POS: project skill directories of the agent hosts)
myrm_agent_harness.core.security.path::safe_join_path (POS: generic filesystem path safety primitives)
myrm_agent_harness.toolkits.storage.base::StorageProvider (POS: unified storage abstraction)
app.core.skills.prebuilt_sync::sync_prebuilt_seeds (POS: prebuilt skill seed synchronizer)
app.core.skills.runtime_metadata::skill_to_runtime_metadata (POS: catalog skill to agent-runtime metadata adapter)
app.core.skills.models::SkillType (POS: catalog skill data models)
app.core.skills.store.service::skills_service (POS: skill CRUD service)
app.core.skills.gates.oauth_availability::wrap_integration_oauth_backend (POS: keeps skill availability consistent
    between Catalog and Agent runtime)
app.core.skills.storage_adapters::SnapshotStoreAdapter (POS: protocol adapter over SQLAlchemyStorage)
app.adapters.skill_optimization.sqlalchemy_storage::SQLAlchemyStorage (POS: bridges framework protocols and SQLAlchemy
    repositories, one session per operation)
app.platform_utils::get_session_factory (POS: platform adapter layer selected by DEPLOY_MODE)

[OUTPUT]
create_skill_backend: assemble the SkillBackend of one agent from prebuilt, user and workspace skills

[POS]
Business-layer skill backend factory. The framework layer only accepts the SkillBackend interface; permission
filtering, path mapping and the prebuilt / user / workspace composition are decided here, then wrapped with
version routing (snapshot / A/B) and the integration-OAuth availability gate. Every skill is served by exactly
one route: `/prebuilt/` lists the enabled prebuilt skills under their SKILL.md names, `/user/` the LOCAL skills
bound to the agent, `/workspace/` the project skill directories.
"""

import asyncio
import logging
from pathlib import Path

from myrm_agent_harness.agent.security import CredentialTrack
from myrm_agent_harness.backends.skills import (
    CompositeSkillBackend,
    InMemorySkillBackend,
    LocalSkillBackend,
    StorageSkillBackend,
    VersionAwareSkillBackend,
)
from myrm_agent_harness.backends.skills import SkillBackendProtocol as SkillBackend
from myrm_agent_harness.backends.skills.types import SkillMetadata, SkillTrust
from myrm_agent_harness.backends.skills.workspace_dirs import WORKSPACE_SKILL_DIRS
from myrm_agent_harness.core.security.path import safe_join_path
from myrm_agent_harness.toolkits.storage.base import StorageProvider

logger = logging.getLogger(__name__)

PREBUILT_SKILLS_PREFIX = "skills/prebuilt"


def _list_local_resources(skill_dir: Path) -> list[str]:
    try:
        return [
            str(item.relative_to(skill_dir))
            for item in skill_dir.rglob("*")
            if item.is_file() and not item.name.startswith(".") and item.name != "SKILL.md"
        ]
    except OSError:
        return []


class _UserSkillBackend:
    """绑定到 Agent 的 LOCAL 技能后端（内部实现）

    LOCAL 技能位于 StorageProvider 根之外的本机目录，直接从该目录读取。技能以运行时名称列出；
    调用方可用该名称或元数据上的 storage_skill_id 取回内容。prebuilt 技能由 `/prebuilt/` 路由按
    SKILL.md 名称提供，不经此后端：同一技能只在一个路由下出现一次，模型看到的名称与目录一致。
    """

    def __init__(self, skills: list[SkillMetadata]):
        self._skills = skills
        self._by_key = {key: skill for skill in skills for key in (skill.name, skill.storage_skill_id) if key}

    def _skill_root(self, skill_key: str) -> str:
        skill = self._by_key.get(skill_key)
        if not skill or not skill.storage_path:
            raise FileNotFoundError(f"User skill not found: {skill_key}")
        return skill.storage_path

    async def list_skills(self) -> list[SkillMetadata]:
        return list(self._skills)

    async def load_skills(self, skill_ids: list[str]) -> list[SkillMetadata]:
        id_set = set(skill_ids)
        return [s for s in self._skills if s.name in id_set or s.storage_skill_id in id_set]

    async def get_skill_content(self, skill_name: str) -> str:
        root = self._skill_root(skill_name)
        return await asyncio.to_thread((Path(root) / "SKILL.md").read_text, encoding="utf-8")

    async def get_skill_resources(self, skill_name: str, path: str) -> bytes:
        root = self._skill_root(skill_name)
        return await asyncio.to_thread(safe_join_path(root, path).read_bytes)

    async def list_skill_resources(self, skill_name: str) -> list[str]:
        try:
            root = self._skill_root(skill_name)
        except FileNotFoundError:
            return []
        return await asyncio.to_thread(_list_local_resources, Path(root))


class _EnabledPrebuiltBackend(InMemorySkillBackend):
    """用户已启用的 prebuilt 技能：元数据驻留内存，内容与资源由 prebuilt 存储提供。"""

    def __init__(self, skills: list[SkillMetadata], store: SkillBackend):
        super().__init__(skills=skills)
        self._store = store
        self._enabled = frozenset(key for skill in skills for key in (skill.name, skill.storage_skill_id) if key)

    def _require_enabled(self, skill_key: str) -> None:
        if skill_key not in self._enabled:
            raise FileNotFoundError(f"Prebuilt skill not enabled: {skill_key}")

    async def get_skill_content(self, skill_name: str) -> str:
        self._require_enabled(skill_name)
        return await self._store.get_skill_content(skill_name)

    async def get_skill_resources(self, skill_name: str, path: str) -> bytes:
        self._require_enabled(skill_name)
        return await self._store.get_skill_resources(skill_name, path)

    async def list_skill_resources(self, skill_name: str) -> list[str]:
        if skill_name not in self._enabled:
            return []
        return await self._store.list_skill_resources(skill_name)


async def create_skill_backend(
    storage: StorageProvider,
    skill_ids: list[str] | None = None,
    user_id: str | None = None,
    workspace_path: str | None = None,
    allowed_prebuilt_ids: frozenset[str] | None = None,
    credential_track: CredentialTrack = CredentialTrack.PERSONAL,
) -> SkillBackend:
    """创建技能后端（业务层工厂）

    自动组装 prebuilt + user + workspace 技能后端。
    首次调用时自动同步 prebuilt_seeds 到存储。

    Args:
        storage: 存储后端（StorageProvider）
        skill_ids: 用户选择的技能 ID 列表（可选）
        user_id: 用户 ID（可选，权限过滤）
        workspace_path: 项目工作目录（可选，用于扫描项目级技能）
        allowed_prebuilt_ids: 用户启用的 prebuilt 技能 ID 白名单。
            None 或空集合 = 不挂载 prebuilt 后端；
            非空 = 仅挂载白名单内的 prebuilt 技能
        credential_track: 本轮可使用的凭证池；凭证门禁据此判定需要凭证的技能是否可用

    Returns:
        组装好的 SkillBackend
    """
    from app.core.skills.prebuilt_sync import sync_prebuilt_seeds
    from app.core.skills.store.service import skills_service

    sync_result = await sync_prebuilt_seeds(storage)
    if sync_result.skill_ids:
        await skills_service.user_config.ensure_prebuilt_enabled_after_sync(list(sync_result.skill_ids))

    prebuilt_backend = StorageSkillBackend(
        storage=storage,
        skills_prefix=PREBUILT_SKILLS_PREFIX,
        default_trust=SkillTrust.TRUSTED,
    )

    routes: dict[str, SkillBackend] = {}

    if skill_ids and user_id:
        user_backend = await _load_user_skill_backend(skill_ids, user_id)
        if user_backend is not None:
            routes["/user/"] = user_backend
            logger.info("Loaded %d local skill(s) bound to the agent", len(await user_backend.list_skills()))

    if allowed_prebuilt_ids is not None and len(allowed_prebuilt_ids) > 0:
        all_prebuilt = await prebuilt_backend.list_skills()
        filtered = [s for s in all_prebuilt if s.name in allowed_prebuilt_ids]
        if filtered:
            routes["/prebuilt/"] = _EnabledPrebuiltBackend(filtered, prebuilt_backend)
            logger.info(
                "Prebuilt whitelist: %d/%d skills allowed",
                len(filtered),
                len(all_prebuilt),
            )

    workspace_backend = _load_workspace_skill_backend(workspace_path)
    if workspace_backend is not None:
        routes["/workspace/"] = workspace_backend

    if allowed_prebuilt_ids is not None:
        if not routes:
            final_backend: SkillBackend = InMemorySkillBackend(skills=[])
            logger.info("Action space: 0 prebuilt skills (whitelist is empty)")
        else:
            final_backend = CompositeSkillBackend(routes=routes)
    elif not routes:
        logger.info("Serving prebuilt skills only (object storage prefix: %s/)", PREBUILT_SKILLS_PREFIX)
        final_backend = prebuilt_backend
    else:
        final_backend = CompositeSkillBackend(routes=routes, default=prebuilt_backend)

    from app.core.skills.gates.oauth_availability import wrap_integration_oauth_backend

    runtime_backend: SkillBackend = final_backend

    # Version awareness: serve the activated version snapshot via the storage protocol
    try:
        from app.adapters.skill_optimization.sqlalchemy_storage import SQLAlchemyStorage
        from app.core.skills.storage_adapters import SnapshotStoreAdapter
        from app.platform_utils import get_session_factory

        # The backend outlives this call and queries the store on every load, so each query opens
        # its own session; one held open would pin a pooled connection and serve a stale snapshot.
        db_storage = SQLAlchemyStorage(session_factory=get_session_factory())

        runtime_backend = VersionAwareSkillBackend(
            base_backend=final_backend,
            snapshot_store=SnapshotStoreAdapter(db_storage),
        )
    except ImportError:
        logger.warning("Skill optimization storage not available, disabled version awareness")
    except Exception as e:
        logger.error("Failed to initialize VersionAwareSkillBackend: %s", e)

    return wrap_integration_oauth_backend(runtime_backend, credential_track=credential_track)


def _load_workspace_skill_backend(
    workspace_path: str | None,
) -> SkillBackend | None:
    """Load project-level and cross-harness skills from workspace directory.

    Scans configured workspace skill directories (.myrm/skills, .cursor/skills,
    .claude/skills, .agents/skills, .codex/skills, .hermes/skills).
    Returns a unified LocalSkillBackend or CompositeSkillBackend for multi-source skills.
    """
    if not workspace_path:
        return None

    root = Path(workspace_path)
    if not root.is_dir():
        return None

    valid_backends: list[LocalSkillBackend] = []
    for skill_dir_name in WORKSPACE_SKILL_DIRS:
        skills_dir = root / skill_dir_name
        if skills_dir.is_dir() and any(skills_dir.iterdir()):
            try:
                backend = LocalSkillBackend(skills_dir)
                logger.info("Loaded workspace skill directory: %s", skills_dir)
                valid_backends.append(backend)
            except (FileNotFoundError, ValueError) as e:
                logger.warning("Skipping invalid workspace skill directory %s: %s", skills_dir, e)

    if not valid_backends:
        return None
    if len(valid_backends) == 1:
        return valid_backends[0]

    routes: dict[str, SkillBackend] = {f"/src_{i}/": b for i, b in enumerate(valid_backends)}
    return CompositeSkillBackend(routes=routes, default=valid_backends[0])


async def _load_user_skill_backend(
    skill_ids: list[str],
    user_id: str,
) -> _UserSkillBackend | None:
    """加载绑定到 Agent 的 LOCAL 技能后端（内部）；绑定的 prebuilt 技能留给 `/prebuilt/` 路由。"""
    from app.core.skills.models import SkillType
    from app.core.skills.runtime_metadata import skill_to_runtime_metadata
    from app.core.skills.store.service import skills_service

    try:
        skills = await skills_service.get_skills_by_ids(skill_ids=skill_ids, skill_type=SkillType.LOCAL)

        metadata_list: list[SkillMetadata] = []
        for skill in skills:
            try:
                metadata_list.append(skill_to_runtime_metadata(skill))
            except ValueError as e:
                logger.warning(f"Skipping skill with invalid name '{skill.name}': {e}")

        if not metadata_list:
            return None

        return _UserSkillBackend(skills=metadata_list)

    except Exception as e:
        logger.error(f"Failed to load user skills for {user_id}: {e}")
        return None
