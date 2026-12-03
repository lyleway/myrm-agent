"""SkillCommandHandler — business-layer handler for skill-bound /commands.

When a user sends a slash command bound to one or more Skills (e.g. /daily-report),
the router delegates here. A binding stores catalog skill IDs, while the agent reads
an invocation by name, so this handler turns the IDs into catalog names and rewrites the
message content to `[use s1,s2,...] [instruction: ...] user_args`, matching the multi-skill
bundle format consumed by the harness `_preload_explicit_skill()`.

[INPUT]
- app.channels.types::InboundMessage (POS: inbound message)
- app.channels.protocols.skill_command::SkillCommandHandler (POS: handler protocol)
- app.core.skills.models::Skill (POS: catalog skill record)

[OUTPUT]
- SkillCatalog: the slice of the skill service this handler reads
- ChannelSkillCommandHandler: SkillCommandHandler protocol implementation

[POS]
Business-layer adapter that resolves the skills a slash command is bound to and
transforms the inbound message for agent execution. Whether the agent serving the chat
may use those skills is decided by its own skill table when the tag is read, not here.
"""

from __future__ import annotations

import dataclasses
import logging
from typing import TYPE_CHECKING, Protocol

from app.channels.types import InboundMessage

if TYPE_CHECKING:
    from app.core.skills.models import Skill

logger = logging.getLogger(__name__)


class SkillCatalog(Protocol):
    """The skill service as this handler reads it: the bound skills that can be loaded, in the order asked."""

    async def get_skills_by_ids(self, skill_ids: list[str]) -> list[Skill]: ...


class ChannelSkillCommandHandler:
    """Resolves skill-bound slash commands by injecting a `[use skill_name]` prefix.

    The agent execution pipeline recognizes `[use skill_name]` (single) and
    `[use s1,s2,s3]` (bundle) as Skill invocation triggers. This handler
    rewrites the message content to match that convention.
    """

    def __init__(self, catalog: SkillCatalog) -> None:
        self._catalog = catalog

    async def __call__(
        self,
        msg: InboundMessage,
        skill_ids: tuple[str, ...],
        user_args: str,
        instruction: str = "",
    ) -> InboundMessage | None:
        """Build a message with Skill invocation injected.

        Returns a modified InboundMessage with `[use skill_name(s)] user_args` as content,
        or None when the command binds no skill or a bound skill cannot be loaded.
        """
        if not skill_ids:
            logger.warning("SkillCommandHandler: empty skill_ids for /%s", msg.content)
            return None

        names = await self._catalog_names(skill_ids)
        if names is None:
            return None

        parts: list[str] = [f"[use {','.join(names)}]"]

        if instruction:
            parts.append(f"[instruction: {instruction}]")

        if user_args:
            parts.append(user_args)

        content = " ".join(parts).strip()
        return dataclasses.replace(msg, content=content)

    async def _catalog_names(self, skill_ids: tuple[str, ...]) -> list[str] | None:
        """Catalog names of the bound skills in binding order, or None when one of them cannot be loaded.

        A local skill's ID (`local::...`) is not even a valid tag token, so the tag carries names. A bundle
        with a disabled or deleted member fails as a whole rather than running as a shorter bundle than bound.
        """
        try:
            skills = await self._catalog.get_skills_by_ids(list(skill_ids))
        except Exception:
            logger.warning("SkillCommandHandler: skill catalog lookup failed for %s", skill_ids, exc_info=True)
            return None

        name_by_id = {skill.id: skill.name for skill in skills}
        missing = [skill_id for skill_id in skill_ids if skill_id not in name_by_id]
        if missing:
            logger.warning("SkillCommandHandler: bound skills cannot be loaded: %s", ", ".join(missing))
            return None
        return [name_by_id[skill_id] for skill_id in skill_ids]
