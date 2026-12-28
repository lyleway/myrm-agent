"""Browser Domain Skills API — read-only listing of the builtin domain skills.

[INPUT]
- myrm_agent_harness.toolkits.browser.domain_skills (POS: builtin DomainSkillStore singleton)

[OUTPUT]
- router: FastAPI APIRouter with the domain skill list endpoint

[POS]
REST entry layer that exposes the builtin domain skills to the settings page.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import APIRouter
from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.browser.domain_skills import DomainSkillManifest, DomainSkillStore

router = APIRouter()


class DomainToolResponse(BaseModel):
    name: str
    description: str
    args: dict[str, dict[str, str]] = Field(default_factory=dict)
    returns_description: str = ""


class DomainSkillResponse(BaseModel):
    id: str
    name: str
    domains: list[str]
    python_tools: dict[str, DomainToolResponse]


def _get_store() -> DomainSkillStore:
    from myrm_agent_harness.toolkits.browser.domain_skills import get_global_domain_skill_store

    return get_global_domain_skill_store()


def _manifest_to_response(manifest: DomainSkillManifest) -> DomainSkillResponse:
    return DomainSkillResponse(
        id=manifest.id,
        name=manifest.name,
        domains=list(manifest.domains),
        python_tools={
            k: DomainToolResponse(
                name=v.name,
                description=v.description,
                args=v.args,
                returns_description=v.returns_description,
            )
            for k, v in manifest.python_tools.items()
        },
    )


@router.get("/domain-skills")
async def list_domain_skills() -> list[DomainSkillResponse]:
    """List the builtin domain skills."""
    return [_manifest_to_response(m) for m in _get_store().list_skills()]
