"""[INPUT]
- ..models::MentionReferenceRequest / MultimodalQuery (POS: request DTOs)
- ..helpers::_append_text_to_query (POS: query text append that leaves the passed query untouched)
- .context::MentionContext (POS: per-turn accumulation state)
- .references::HANDLERS (POS: reference type → handler registry)
- .xml (POS: XML fragment and inline budget primitives)

[OUTPUT]
- _build_mention_reference_context: expand the structured references into one prompt context block
- _inject_mentioned_files_into_query: append that block to the user query

[POS]
The @-mention pipeline. It owns the dispatch order, the per-message reference limit and the token-budget
warnings; each handler judges the byte budget of its own fragment against the shared per-file and total
limits (`xml._can_inline`) and reports the bytes it used.
"""

from __future__ import annotations

import logging
from pathlib import Path

from ..helpers import _append_text_to_query
from ..models import MentionReferenceRequest, MultimodalQuery
from .context import MentionContext
from .references import HANDLERS
from .xml import _xml_error, _xml_omitted

logger = logging.getLogger(__name__)

_MENTION_MAX_FILES = 10


async def _build_mention_reference_context(
    mention_references: list[MentionReferenceRequest],
    workspace_dir: str,
    max_context_tokens: int | None = None,
    agent_id: str | None = None,
    web_fetch_enabled: bool = True,
) -> tuple[str, list[str], int]:
    """Read structured GUI @ references and build prompt context.

    ``web_fetch_enabled`` says whether the turn's agent has web_fetch_tool; @url references point the model at it.
    """

    from myrm_agent_harness.utils.text_utils import get_token_count

    workspace_real = str(Path(workspace_dir).expanduser().resolve())
    context = MentionContext(workspace_real=workspace_real, agent_id=agent_id, web_fetch_enabled=web_fetch_enabled)

    # Token budget limits (25% soft, 50% hard)
    soft_limit = int(max_context_tokens * 0.25) if max_context_tokens else 999_999_999
    hard_limit = int(max_context_tokens * 0.50) if max_context_tokens else 999_999_999

    for ref in mention_references[:_MENTION_MAX_FILES]:
        handler = HANDLERS.get(ref.type)
        if handler is None:
            context.parts.append(_xml_error(ref.label or ref.type, "unsupported reference"))
            continue
        await handler(ref, context)

    # Dropping the rest unannounced would let the model and the user take the answer for one built on every source.
    omitted = mention_references[_MENTION_MAX_FILES:]
    if omitted:
        context.parts.append(_xml_omitted(_MENTION_MAX_FILES, [ref.label or ref.path or ref.type for ref in omitted]))
        context.warnings.append(
            f"Only the first {_MENTION_MAX_FILES} of {len(mention_references)} references were read; {len(omitted)} skipped"
        )

    if not context.parts:
        return "", [], 0

    final_content = "\n\n<mentioned_files>\n" + "\n".join(context.parts) + "\n</mentioned_files>"
    total_tokens = get_token_count(final_content)

    if total_tokens > hard_limit:
        context.warnings.append(f"Context size {total_tokens} tokens exceeds 50% limit ({hard_limit} tokens)")
    elif total_tokens > soft_limit:
        context.warnings.append(f"Warning: Context size {total_tokens} tokens exceeds 25% soft limit ({soft_limit} tokens)")

    return final_content, context.warnings, total_tokens


def _inject_mentioned_files_into_query(
    query: MultimodalQuery,
    context: str,
) -> MultimodalQuery:
    """Append mentioned file context to the user query."""
    return _append_text_to_query(query, context) if context else query
