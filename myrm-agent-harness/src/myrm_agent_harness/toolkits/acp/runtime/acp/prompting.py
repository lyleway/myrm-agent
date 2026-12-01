"""One ACP prompt of a turn: sent to the agent, and the events it causes read back as they arrive.

[INPUT]
- toolkits.acp.runtime._base::KEEPALIVE_SECONDS, working_status (POS: Base class for RuntimeBackend implementations.)
- toolkits.acp.runtime.acp.callback::AcpCallbackHandler (POS: ACP callback handler for the AcpRuntime backend.)
- toolkits.acp.runtime.image_blocks::ImageBlock (POS: Image input shared by CliRuntime and AcpRuntime)
- toolkits.acp.types::RuntimeEvent (POS: ACP runtime type definitions layer. Provides all ACP-related core abstractions and data structures, serving as the foundation for the entire ACP module.)
- acp (POS: ACP SDK; optional extra, imported when a prompt is sent)

[OUTPUT]
- run_prompt: send the text of a turn, then its images, and tell the handler how the prompt ended
- settle_prompt: end the prompt of a turn that is over, and report how it ended
- consume_events: the events of the handler's queue as they arrive, with a ``working`` report while the agent is silent

[POS]
The two halves of an ACP turn that run side by side (the prompt request, and the stream it causes), apart from the
decisions AcpRuntime takes around them (connecting, opening the session, closing the turn).
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncGenerator
from typing import TYPE_CHECKING

from myrm_agent_harness.toolkits.acp.runtime._base import KEEPALIVE_SECONDS, working_status
from myrm_agent_harness.toolkits.acp.runtime.acp.callback import AcpCallbackHandler
from myrm_agent_harness.toolkits.acp.runtime.image_blocks import ImageBlock
from myrm_agent_harness.toolkits.acp.types import RuntimeEvent

if TYPE_CHECKING:
    from acp import ClientSideConnection

logger = logging.getLogger(__name__)


async def run_prompt(
    conn: ClientSideConnection,
    prompt: str,
    blocks: list[ImageBlock],
    handler: AcpCallbackHandler,
    agent_session_id: str,
) -> None:
    """Run the ACP prompt (the text, then its images) and signal completion via the handler's queue."""
    from acp.schema import ImageContentBlock, TextContentBlock

    content: list[TextContentBlock | ImageContentBlock] = [TextContentBlock(type="text", text=prompt)]
    content.extend(ImageContentBlock(type="image", data=block.data, mime_type=block.media_type) for block in blocks)
    try:
        response = await conn.prompt(prompt=content, session_id=agent_session_id)
        handler.mark_done(response.stop_reason)
    except Exception as exc:
        handler.mark_done(f"error:{type(exc).__name__}")
        raise


async def settle_prompt(prompt_task: asyncio.Task[None], *, drained: bool, owner: str) -> None:
    """End the prompt of a turn that is over (cancelled when it still runs), and report how it ended.

    A failure of the prompt is raised only once the events were consumed to the end (``drained``): it then surfaces as
    an error event, the way ``CliRuntime`` reports a failed turn, instead of degrading to a silent ``DONE``. When the
    consumer closed the turn first (a stop that ended the agent) the caller is gone, and raising would replace that
    close, so the base runtime would yield an error event from a generator that is being closed: it is logged at INFO.
    """
    if not prompt_task.done():
        prompt_task.cancel()
    try:
        await prompt_task
    except asyncio.CancelledError:
        pass
    except Exception as exc:
        if not drained:
            logger.info("acp_prompt_task_failed_after_close name=%s error=%s", owner, exc)
        else:
            logger.error("acp_prompt_task_failed name=%s", owner, exc_info=True)
            raise


async def consume_events(
    handler: AcpCallbackHandler,
    session_id: str,
    *,
    silence_seconds: float = KEEPALIVE_SECONDS,
) -> AsyncGenerator[RuntimeEvent]:
    """Consume RuntimeEvents from the handler's queue in real-time.

    An agent that says nothing for ``silence_seconds`` (one long tool call) is reported as still working, so a
    host that watches for activity does not take the quiet for a hang.
    """
    started = time.monotonic()
    while True:
        try:
            event = await asyncio.wait_for(handler.event_queue.get(), timeout=silence_seconds)
        except TimeoutError:
            yield working_status(session_id, time.monotonic() - started)
            continue
        if event is None:
            break
        yield event
