"""Real-model check of the curator's consolidation the way the product runs it: preview asks the model, execute applies that plan.

The preview and execute endpoints run as the API serves them, the model is the real one (``TransportChatModel``, built the way
the product builds one) and the skills are written and archived by the real ``SkillCreationService`` on a temporary directory.
Only the edges of the environment are pinned: which skills a scan finds, the curator config and the usage stats, so the skills
of the machine running the test never take part.

Three skills that say the same thing about commit messages and two that are unrelated are the whole library. The model decides
what to do with the family; what the test holds it to is what the product promises:

  - the preview is a plan, not a 502 (the 502 is what the judge raises when it could not read the model's answer);
  - the plan touches only the family, and gives a reason;
  - execute applies exactly the previewed plan: every source is archived, the target is there, and the unrelated skills are
    left alone.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from myrm_agent_harness.agent.skills.curator.consolidation.types import ConsolidationActionType
from myrm_agent_harness.backends.skills.curator_config import CuratorConfig
from myrm_agent_harness.backends.skills.stats_collector import SkillStatsCollector
from myrm_agent_harness.backends.skills.types import SkillMetadata
from myrm_agent_harness.toolkits.llms import TransportChatModel

from app.api.skills.curator import ConsolidationExecuteRequest, consolidation_execute, consolidation_preview
from app.core.skills.creation.service import SkillCreationService
from app.core.skills.curator.local_skills import LocalSkillScan
from tests.api.agent.utils import get_base_model_config

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.integration,
    pytest.mark.skipif(not os.environ.get("BASIC_API_KEY"), reason="Live E2E requires BASIC_API_KEY"),
]

# A reasoning model spends its output budget on hidden reasoning before the answer starts; a smaller cap leaves the answer empty.
_OUTPUT_TOKEN_BUDGET = 16384

_FAMILY = {
    "git-commit-message": "Write a conventional commit message (type, scope, imperative subject) for the staged changes.",
    "git-commit-style": "Format commit messages as conventional commits with a type, an optional scope and an imperative subject under 72 characters.",
    "git-commit-format": "Compose a commit message in the conventional commit format with a type prefix and an imperative subject line.",
}
_UNRELATED = {
    "incident-response": "Triage and communicate a production incident.",
    "release-notes": "Draft release notes from the pull requests merged since the last release.",
}


@pytest.fixture
def llm() -> TransportChatModel:
    config = get_base_model_config()
    return TransportChatModel(
        model=str(config["model"]),
        api_key=str(config.get("api_key") or ""),
        api_base=str(config.get("base_url") or "").strip() or None,
        temperature=0,
        max_tokens=_OUTPUT_TOKEN_BUDGET,
    )


async def _save(service: SkillCreationService, name: str, description: str) -> SkillMetadata:
    saved = await service.save_skill(name, f"---\nname: {name}\ndescription: {description}\n---\n# {name}\n\n{description}\n")
    assert saved.success, saved.error
    return SkillMetadata(name=name, description=description, storage_path=saved.saved_path)


def _is_archived(skill: SkillMetadata) -> bool:
    ledger = Path(skill.storage_path or "") / ".stats.json"
    return ledger.exists() and json.loads(ledger.read_text(encoding="utf-8"))["lifecycle_status"] == "archived"


@contextmanager
def _library_of(llm: TransportChatModel, service: SkillCreationService, skills: list[SkillMetadata]) -> Iterator[None]:
    config = CuratorConfig(enabled=True, consolidation_enabled=True, consolidation_min_skills=3, consolidation_min_cluster_size=3)
    scan = LocalSkillScan(skills=skills, installed_names=frozenset())
    with (
        patch("app.core.skills.curator.consolidation._get_consolidation_deps", AsyncMock(return_value=(llm, service))),
        patch("app.core.skills.curator.consolidation.scan_local_skills", AsyncMock(return_value=scan)),
        patch("app.core.skills.curator.consolidation.bound_skill_names", AsyncMock(return_value=frozenset())),
        patch("app.core.skills.curator.consolidation.get_curator_config", return_value=config),
        patch("app.core.skills.curator.consolidation.get_stats_collector", return_value=SkillStatsCollector()),
    ):
        yield


async def test_the_curator_previews_and_applies_a_consolidation_of_duplicate_skills(
    llm: TransportChatModel, tmp_path: Path
) -> None:
    service = SkillCreationService(base_path=tmp_path)
    library = {name: await _save(service, name, description) for name, description in {**_FAMILY, **_UNRELATED}.items()}

    with _library_of(llm, service, list(library.values())):
        preview = await consolidation_preview()
        print(f"E2E_CURATOR_PREVIEW: {[(a.action_type, a.target_skill, a.source_skills) for a in preview.actions]}", flush=True)
        executed = await consolidation_execute(ConsolidationExecuteRequest(plan_token=preview.plan_token))
        print(f"E2E_CURATOR_EXECUTE: {executed.summary}", flush=True)

    assert preview.actions, "three skills that say the same thing were left alone"
    acted_on = {name for action in preview.actions for name in action.source_skills}
    assert acted_on <= set(_FAMILY), preview.actions
    assert all(action.reasoning.strip() for action in preview.actions), preview.actions
    assert executed.failure_count == 0, executed
    assert {name for name, skill in library.items() if _is_archived(skill)} == acted_on
    for action in preview.actions:
        assert (tmp_path / action.target_skill / "SKILL.md").is_file(), action
        if action.action_type == ConsolidationActionType.MERGE:
            assert not _is_archived(library[action.target_skill]), action
