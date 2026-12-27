"""MemoryManager mixin module (internal). Do not import directly."""

from __future__ import annotations

from typing import Literal

from myrm_agent_harness.toolkits.memory._manager.host import MemoryManagerHost
from myrm_agent_harness.toolkits.memory._manager.shared import (
    EpisodicMemory,
    MemoryWriteTarget,
    ProceduralMemory,
    ProfileAttributeSnapshot,
    RuleSource,
    SemanticMemory,
)


class MemoryManagerConvenienceMixin(MemoryManagerHost):
    """Typed shortcuts over ``store``.

    The ``add_*`` helpers store at once: they serve the user's own edits and the framework's internal writes.
    ``honor_approval=True`` is for a write the agent decided on its own: an approval-gated manager then queues the
    candidate (returned carrying ``metadata["_pending_id"]``, not yet stored) instead of persisting it.
    """

    # ── Convenience: Profile ──

    async def set_profile_attribute(
        self,
        key: str,
        value: str,
        *,
        _force_pending: bool = False,
        source_chat_id: str | None = None,
    ) -> str | None:
        """Set a profile attribute. Returns pending_id if approval is required, else None.

        ``source_chat_id`` is the chat the value was inferred or saved in: a queued proposal is deleted with that chat,
        and so is the working state once live. A write from a deleted chat is refused (returns ``""``).
        """
        approval_required = True if _force_pending else self.approval_required
        return await self._governance.set_profile_attribute(
            key,
            value,
            approval_required=approval_required,
            source_chat_id=source_chat_id,
        )

    async def set_system_profile_attribute(self, key: str, value: str) -> None:
        """Set a profile attribute from system-level automation (bypasses user approval).

        Unlike ``set_profile_attribute``, this always writes immediately regardless
        of the ``approval_required`` flag.  Intended for internal producers of trusted,
        system-generated data.  Security scanning is still applied.
        """
        await self._governance.set_profile_attribute(key, value, approval_required=False)

    async def delete_system_profile_attribute(self, key: str) -> bool:
        """Remove a system-managed profile key (bypasses approval)."""
        return await self._rel().delete_profile(key, namespaces=self._namespaces)

    async def get_profile_attribute(self, key: str) -> str | None:
        return await self._governance.get_profile_attribute(key)

    async def get_profile_attribute_snapshot(self, key: str) -> ProfileAttributeSnapshot:
        return await self._rel().get_profile_snapshot(key, namespaces=self._namespaces)

    async def restore_profile_attributes(self, values: dict[str, str | None]) -> int:
        """Restore profile keys directly for audited rollback flows."""

        restored = 0
        relational = self._rel()
        for key, value in values.items():
            if value is None:
                if await relational.delete_profile(key, namespaces=self._namespaces):
                    restored += 1
            else:
                await relational.set_profile(key, value, scope=self._scope)
                restored += 1
        return restored

    # ── Convenience: Knowledge (Semantic) ──

    async def add_knowledge(
        self,
        content: str,
        *,
        importance: float = 0.5,
        tags: list[str] | None = None,
        source_chat_id: str | None = None,
        write_target: MemoryWriteTarget = "bound",
        honor_approval: bool = False,
    ) -> SemanticMemory:
        memory = self._writer.build_knowledge(
            content=content,
            importance=importance,
            tags=tags,
            source_chat_id=source_chat_id,
            write_target=write_target,
        )
        result = await self.store(memory, _bypass_approval=not honor_approval)
        return result if isinstance(result, SemanticMemory) else memory

    # ── Convenience: Events (Episodic) ──

    async def add_event(
        self,
        content: str,
        *,
        event_type: str = "conversation",
        related_entities: list[str] | None = None,
        source_chat_id: str | None = None,
        source_message_id: str | None = None,
        subtask_phase: Literal["analyze", "locate", "edit", "verify"] | None = None,
        is_failure_attempt: bool = False,
        failure_reason: str | None = None,
        negative_lesson: str | None = None,
        confidence_tier: Literal["strong", "weak", "shadow"] = "strong",
        write_target: MemoryWriteTarget = "bound",
        honor_approval: bool = False,
    ) -> EpisodicMemory:
        memory = self._writer.build_event(
            content=content,
            event_type=event_type,
            related_entities=related_entities,
            source_chat_id=source_chat_id,
            source_message_id=source_message_id,
            subtask_phase=subtask_phase,
            is_failure_attempt=is_failure_attempt,
            failure_reason=failure_reason,
            negative_lesson=negative_lesson,
            confidence_tier=confidence_tier,
            write_target=write_target,
        )
        result = await self.store(memory, _bypass_approval=not honor_approval)
        return result if isinstance(result, EpisodicMemory) else memory

    async def add_pitfall(
        self,
        content: str,
        *,
        failure_reason: str,
        negative_lesson: str,
        subtask_phase: Literal["analyze", "locate", "edit", "verify"] | None = None,
        confidence_tier: Literal["strong", "weak", "shadow"] = "strong",
        related_entities: list[str] | None = None,
        source_chat_id: str | None = None,
        source_message_id: str | None = None,
        write_target: MemoryWriteTarget = "bound",
        honor_approval: bool = False,
    ) -> EpisodicMemory:
        memory = self._writer.build_pitfall(
            content=content,
            failure_reason=failure_reason,
            negative_lesson=negative_lesson,
            subtask_phase=subtask_phase,
            confidence_tier=confidence_tier,
            related_entities=related_entities,
            source_chat_id=source_chat_id,
            source_message_id=source_message_id,
            write_target=write_target,
        )
        result = await self.store(memory, _bypass_approval=not honor_approval)
        return result if isinstance(result, EpisodicMemory) else memory

    # ── Convenience: Rules (Procedural) ──

    async def add_rule(
        self,
        trigger: str,
        action: str,
        *,
        source: RuleSource = RuleSource.USER_EXTRACTED,
        source_chat_id: str | None = None,
        honor_approval: bool = False,
    ) -> ProceduralMemory:
        memory = self._writer.build_rule(
            trigger=trigger,
            action=action,
            source=source,
            source_chat_id=source_chat_id,
        )
        result = await self.store(memory, _bypass_approval=not honor_approval)
        return result if isinstance(result, ProceduralMemory) else memory
