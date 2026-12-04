"""Fixtures of the channel-bridge tests."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio
from myrm_agent_harness.toolkits.storage.local import LocalStorageBackend
from sqlalchemy import delete

from app.core.skills import prebuilt_sync
from app.core.skills.models import Skill
from app.core.skills.providers.local import LocalSkillsProvider
from app.core.skills.store.service import SkillsService
from app.database.models import UserConfig
from app.database.repositories.uow import UnitOfWork


@pytest.fixture
async def topic_channel() -> AsyncIterator[str]:
    """A channel of its own: the stored topic config and its write generation are per channel."""
    name = f"topics{uuid.uuid4().hex[:8]}"
    yield name
    async with UnitOfWork(write=True) as uow:
        assert uow.session is not None
        await uow.session.execute(delete(UserConfig).where(UserConfig.config_key.like(f"%{name}%")))


@pytest_asyncio.fixture
async def service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SkillsService:
    """The real skill service on a scratch storage, with the curated prebuilt skills enabled."""
    monkeypatch.setattr(prebuilt_sync, "_synced", False)
    storage = LocalStorageBackend(str(tmp_path / "storage"))
    svc = SkillsService(storage=storage)
    synced = await prebuilt_sync.sync_prebuilt_seeds(storage)
    await svc.user_config.ensure_prebuilt_enabled_after_sync(list(synced.skill_ids))
    return svc


@pytest.fixture
def local_skill(tmp_path: Path) -> Skill:
    """A local skill scanned from a scratch directory, the way the skill service lists local skills."""
    skill_dir = tmp_path / "local-skills" / "probe-local"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: probe-local\ndescription: A local probe skill\n---\n# probe-local\n", encoding="utf-8"
    )
    return LocalSkillsProvider([str(tmp_path / "local-skills")]).scan_all()[0]
