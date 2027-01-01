"""[INPUT]
- myrm_agent_harness.toolkits.llms.image.image_engine::ImageGenerationTools (POS: edit one image / list models)
- myrm_agent_harness.toolkits.llms.image.async_image_engine::AsyncImageGenerationTools (POS: one-task-per-image enqueue)
- myrm_agent_harness.toolkits.llms.image.models::ImageGenerationConfig (POS: shared engine config)
- myrm_agent_harness.toolkits.llms.media_inputs::resolve_media_inputs (POS: the single reference resolver)
- myrm_agent_harness.utils.mime_types::sniff_image_mime (POS: image container detection)
- app.ai_agents.media_tools.input_policy::build_media_input_policy, keep_image_size (POS: reference-resolution policy and its size-keeping variant)
- myrm_agent_harness.utils.runtime.progress_sink::announce_tool_result (POS: tells the chat stream what generate and edit answered)
- app.ai_agents.media_tools.task_results (POS: shared error, started-tasks and status results)
- app.ai_agents.media_tools.workspace_export::WorkspaceExporter (POS: copies a result's media into the workspace)
- app.tasks.task_payload_crypto::seal_task_payload_secrets (POS: payload secret sealing)

[OUTPUT]
- create_image_generation_tool(): LangChain BaseTool adapter for image generation

[POS]
LangChain adapter of the image engines. ``generate`` enqueues one background task per image (``n`` tasks) and answers
with the task list; ``edit`` answers in the call; ``status`` (optionally waiting for a running task) and ``list`` read
the queue and the model catalog. Every failure is an explicit error result, and a parameter that belongs to another
action is refused instead of dropped. ``generate`` and ``edit`` also announce their answer to the chat stream, which is
where the message gets the card of what they produced.
A finished image is also copied into the agent's workspace; the ``status`` and ``edit`` results name the copy in
``workspace_files``. The source of an edit with a mask keeps its resolution, as the mask does.
``quality`` is sent on the OpenAI-compatible wire only (``openai_chat``, ``azure_openai``), for generation and edit
alike; Gemini, Stability and MiniMax requests do not carry it.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from langchain_core.tools import BaseTool

from myrm_agent_harness.toolkits.llms.image.async_image_engine import AsyncImageGenerationTools
from myrm_agent_harness.toolkits.llms.image.image_engine import ImageGenerationTools
from myrm_agent_harness.toolkits.llms.image.models import ImageGenerationConfig
from myrm_agent_harness.toolkits.llms.media_inputs import MediaInputError, resolve_media_inputs
from myrm_agent_harness.toolkits.llms.media_task_types import TASK_TYPE_IMAGE_GENERATE
from myrm_agent_harness.utils.mime_types import sniff_image_mime
from myrm_agent_harness.utils.runtime.progress_sink import announce_tool_result
from pydantic import BaseModel, Field

from app.ai_agents.media_tools.input_policy import build_media_input_policy, keep_image_size
from app.ai_agents.media_tools.task_results import (
    MAX_WAIT_SECONDS,
    WAIT_SECONDS_DESCRIPTION,
    media_task_status_result,
    media_task_store,
    started_tasks_result,
    tool_error,
)
from app.ai_agents.media_tools.workspace_export import WorkspaceExporter
from app.tasks.task_payload_crypto import seal_task_payload_secrets

logger = logging.getLogger(__name__)

_TOOL_NAME = "image_tool"
_TOOL_DESCRIPTION = (
    "Generate or edit images. Each generated image is a background task whose result appears in the chat by itself, "
    "so never repeat its media:// address in your reply. "
    "action='generate': new images from a text prompt; reference_image_urls steer the style or content. "
    "action='edit': change one existing image as the prompt says (optional mask_url); answers in the call and needs a "
    "model that edits images. "
    "action='status': state and result of a task_id, which is also how to get the media:// address of an earlier image; "
    "wait_seconds waits for a task that is still running. "
    "action='list': the available models and what they support. "
    "A finished image is also copied into the workspace for bash and file tools: `workspace_files` (in the `result` of "
    "status, or in the edit answer) lists its path; without that field there is no copy."
)


class ImageToolInput(BaseModel):
    action: Literal["generate", "edit", "list", "status"] = Field(
        default="generate",
        description="Action to perform: 'generate', 'edit', 'list' or 'status'.",
    )
    prompt: str = Field(
        default="",
        description="Detailed description of the image to generate, or the changes to make for edit (required for generate and edit).",
    )
    size: str | None = Field(
        default=None,
        description=(
            "Image size as WIDTHxHEIGHT. Both sides must be divisible by 16, so send the nearest valid size instead "
            "of a size the user names (1920x1080 -> 1920x1088), and keep the aspect ratio at most 3:1 "
            "(e.g. '1536x1024', '2048x1152'). Never pass aspect ratios such as '16:9'."
        ),
    )
    quality: Literal["low", "medium", "high"] | None = Field(
        default=None,
        description="Rendering quality; omit it to let the model decide.",
    )
    n: int = Field(
        default=1,
        ge=1,
        le=4,
        description="How many images to generate (1-4); each one is its own task. Not for edit.",
    )
    reference_image_urls: list[str] | None = Field(
        default=None,
        description="Reference images for generate: media:// references from earlier results, workspace file paths or http(s) URLs.",
    )
    image_url: str | None = Field(
        default=None,
        description="Image to modify when action='edit': a media:// reference, workspace file path or http(s) URL.",
    )
    mask_url: str | None = Field(
        default=None,
        description="Optional mask for action='edit', same forms as image_url; transparent areas are regenerated.",
    )
    task_id: str | None = Field(
        default=None,
        description="Task ID from an earlier generate result (required when action='status').",
    )
    wait_seconds: int | None = Field(default=None, ge=1, le=MAX_WAIT_SECONDS, description=WAIT_SECONDS_DESCRIPTION)


# The action that owns each parameter of a single action (prompt, size, quality and n are shared and not listed).
_PARAMETER_OWNER = {
    "reference_image_urls": "generate",
    "image_url": "edit",
    "mask_url": "edit",
    "task_id": "status",
    "wait_seconds": "status",
}


def _passed(value: str | int | Sequence[str] | None) -> bool:
    """Whether the model gave a value; an empty string or list means the same as leaving the parameter out."""
    if value is None:
        return False
    if isinstance(value, int):
        return True
    if isinstance(value, str):
        return bool(value.strip())
    return any(item.strip() for item in value)


def _foreign_parameter(action: str, **given: str | int | Sequence[str] | None) -> str | None:
    """The error for the first parameter the model passed although another action owns it, or ``None``.

    Acting on the call anyway would drop the parameter silently and return an image that differs from what was asked.
    """
    for name, value in given.items():
        owner = _PARAMETER_OWNER[name]
        if owner != action and _passed(value):
            return f"{name} is a parameter of action={owner}, not of action={action}; use that action or leave it out"
    return None


def create_image_generation_tool(
    config: ImageGenerationConfig,
    *,
    allowed_roots: Sequence[str] = (),
    task_user_id: str = "default",
    agent_id: str | None = None,
    chat_id: str | None = None,
) -> BaseTool:
    """Build ``image_tool`` for the image model in ``config``.

    ``allowed_roots`` are the workspace folders the agent's file references may point into; the first one also receives
    the copies of the finished images.
    """
    from langchain_core.tools import tool

    editor = ImageGenerationTools(config)
    policy = build_media_input_policy(allowed_roots)
    exporter = WorkspaceExporter.for_workspace(allowed_roots, user_id=task_user_id, chat_id=chat_id)

    async def _generate(
        prompt: str,
        *,
        size: str | None,
        quality: str | None,
        n: int,
        reference_image_urls: list[str] | None,
    ) -> str:
        if not prompt.strip():
            return tool_error("prompt is required when action=generate")
        try:
            task_store = media_task_store()
        except RuntimeError as exc:
            logger.warning("Task store unavailable for image generation: %s", exc)
            return tool_error("Task store unavailable")

        enqueuer = AsyncImageGenerationTools(config, task_store, payload_postprocessor=seal_task_payload_secrets)
        references = [ref.strip() for ref in reference_image_urls or [] if ref.strip()]
        task_ids = [
            await enqueuer.generate_image(
                prompt,
                size=size,
                quality=quality,
                reference_image_urls=references or None,
                allowed_roots=allowed_roots,
                user_id=task_user_id,
                agent_id=agent_id,
                chat_id=chat_id,
            )
            for _ in range(n)
        ]
        return await announce_tool_result(
            _TOOL_NAME,
            started_tasks_result(
                TASK_TYPE_IMAGE_GENERATE,
                task_ids,
                message="Generation started; each image appears in the chat when it is ready.",
            ),
        )

    async def _edit(
        prompt: str,
        *,
        size: str | None,
        quality: str | None,
        n: int,
        image_url: str | None,
        mask_url: str | None,
    ) -> str:
        if not image_url or not image_url.strip():
            return tool_error("image_url is required when action=edit")
        if not prompt.strip():
            return tool_error("prompt is required when action=edit")
        if n > 1:
            return tool_error("edit returns one image per call; call it again for another variation, or use action=generate")
        mask_ref = (mask_url or "").strip()
        try:
            # A mask fits only an image of its own size, so the source of a masked edit is not downsized.
            source_policy = keep_image_size(policy) if mask_ref else policy
            (image,) = await resolve_media_inputs([image_url], "image", source_policy, field_name="image_url")
            mask: bytes | None = None
            if mask_ref:
                # A mask carries its meaning in its transparency, which the downsizing hook would flatten.
                (mask,) = await resolve_media_inputs([mask_ref], "image", replace(policy, image_hook=None), field_name="mask_url")
        except MediaInputError as exc:
            return tool_error(str(exc))
        answer = await editor.edit_image(
            image,
            prompt,
            mask=mask,
            size=size,
            quality=quality,
            image_mime=sniff_image_mime(image),
            image_size_bytes=len(image),
        )
        return await announce_tool_result(_TOOL_NAME, await exporter.complete_json(answer) if exporter is not None else answer)

    @tool(_TOOL_NAME, args_schema=ImageToolInput)
    async def image_tool(
        action: Literal["generate", "edit", "list", "status"] = "generate",
        prompt: str = "",
        size: str | None = None,
        quality: Literal["low", "medium", "high"] | None = None,
        n: int = 1,
        reference_image_urls: list[str] | None = None,
        image_url: str | None = None,
        mask_url: str | None = None,
        task_id: str | None = None,
        wait_seconds: int | None = None,
    ) -> str:
        """Generate, edit, poll the status of, or list images."""
        if action == "list":
            return editor.list_models()
        if action == "status":
            return await media_task_status_result(task_id, wait_seconds, exporter=exporter)
        foreign = _foreign_parameter(
            action,
            reference_image_urls=reference_image_urls,
            image_url=image_url,
            mask_url=mask_url,
            task_id=task_id,
            wait_seconds=wait_seconds,
        )
        if foreign:
            return tool_error(foreign)
        if action == "edit":
            return await _edit(prompt, size=size, quality=quality, n=n, image_url=image_url, mask_url=mask_url)
        return await _generate(
            prompt,
            size=size,
            quality=quality,
            n=n,
            reference_image_urls=reference_image_urls,
        )

    image_tool.description = _TOOL_DESCRIPTION
    return image_tool
