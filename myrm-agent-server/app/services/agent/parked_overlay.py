"""The security overlay a turn keeps for its chat while it waits at an interrupt.

[INPUT]
- app.core.security.session_overlay::SecurityOverlaySpec (POS: 请求级安全覆盖)
- app.database.repositories.chat_parked_overlay_repo::ChatParkedOverlayRepository (POS: 停靠回合安全覆盖仓储)
- app.platform_utils::get_session_factory (POS: database sessions)

[OUTPUT]
- park_security_overlay: keep the overlay of a turn that parks at an interrupt
- continue_parked_security_overlay: the overlay a resume runs under, continued from the parked one

[POS]
停靠回合安全覆盖的持久化。覆盖按聊天 id 存放在独立表中，不挂在可回收的执行单元里，也不依赖聊天行：新会话的行在
第一次生成事件才提交，而澄清可能先于它。空闲回收与进程重启之后，续写仍能取回停靠时的姿态。
"""

from __future__ import annotations

from app.core.security.session_overlay import SecurityOverlaySpec
from app.database.repositories.chat_parked_overlay_repo import ChatParkedOverlayRepository
from app.platform_utils import get_session_factory


async def park_security_overlay(chat_id: str, overlay: SecurityOverlaySpec | None) -> None:
    """Keep the overlay of the turn that parks, replacing the one kept before.

    Only the newest parked turn can have a pending interrupt: a run that reaches the graph takes its input over the
    interrupts before it, and every parked turn writes here before its card leaves the server.
    """
    payload = (overlay or SecurityOverlaySpec()).model_dump(mode="json")
    async with get_session_factory()() as db:
        await ChatParkedOverlayRepository.put(db, chat_id, payload)
        await db.commit()


async def continue_parked_security_overlay(chat_id: str, resuming: SecurityOverlaySpec | None) -> SecurityOverlaySpec | None:
    """The overlay a resume runs under: the stricter of the parked turn's and its own, or its own when nothing is parked.

    Only a resume reads the kept overlay, and no other run clears it: a run that fails before the graph takes its input
    leaves the interrupt pending, and that interrupt's resume still needs the posture. A stored value that does not parse
    raises rather than letting the resume run without the parked posture.
    """
    async with get_session_factory()() as db:
        stored = await ChatParkedOverlayRepository.get(db, chat_id)
    if stored is None:
        return resuming
    return (resuming or SecurityOverlaySpec()).continuing(SecurityOverlaySpec.model_validate(stored))
