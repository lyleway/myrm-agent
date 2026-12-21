"""[INPUT]
- ..models::MentionReferenceRequest / MultimodalQuery (POS: request DTOs)
- ..helpers::_append_text_to_query (POS: query text append that leaves the passed query untouched)
- .context::MentionContext (POS: per-turn accumulation state)
- ..reference_warnings::ContextReferenceWarning (POS: user-facing notice of a turn's @ references)
- .references::HANDLERS (POS: reference type → handler registry)
- .workspace_path::resolve_workspace_path (POS: workspace-confined join + the workspace-relative name the model reads)
- .xml (POS: XML fragment and inline budget primitives)

[OUTPUT]
- _build_mention_reference_context: expand the structured references into one prompt context block; names the stored files
  whose content the block could not carry
- _inject_mentioned_files_into_query: append that block to the user query

[POS]
The @-mention pipeline. It owns the dispatch order, the per-message reference limit and the token-budget
warnings; each handler judges the byte budget of its own fragment against the shared per-file and total
limits (`xml._can_inline`) and reports the bytes it used. A workspace reference past the limit is named by its
workspace-relative path, the same name its block would have carried.
"""

from __future__ import annotations

import logging
from pathlib import Path

from ..helpers import _append_text_to_query
from ..models import MentionReferenceRequest, MultimodalQuery
from ..reference_warnings import ContextReferenceWarning
from .context import MentionContext
from .references import HANDLERS
from .workspace_path import resolve_workspace_path
from .xml import _xml_error, _xml_omitted

logger = logging.getLogger(__name__)

_MENTION_MAX_FILES = 10
_WORKSPACE_PATH_TYPES = frozenset({"workspace_file", "workspace_folder"})
# Shares of the model's context window above which the expanded references are reported to the user.
_SOFT_LIMIT_PERCENT = 25
_HARD_LIMIT_PERCENT = 50


async def _build_mention_reference_context(
    mention_references: list[MentionReferenceRequest],
    workspace_dir: str,
    max_context_tokens: int | None = None,
    agent_id: str | None = None,
    web_fetch_enabled: bool = True,
    *,
    unread_stored_file_ids: list[str] | None = None,
) -> tuple[str, list[ContextReferenceWarning], int]:
    """Read structured GUI @ references and build prompt context.

    ``web_fetch_enabled`` says whether the turn's agent has web_fetch_tool; @url references point the model at it.
    ``unread_stored_file_ids`` receives the ids of the stored files whose content the block could not carry: the caller
    puts them in the workspace, where a tool can read them.
    """

    from myrm_agent_harness.utils.text_utils import get_token_count

    workspace_real = str(Path(workspace_dir).expanduser().resolve())
    context = MentionContext(workspace_real=workspace_real, agent_id=agent_id, web_fetch_enabled=web_fetch_enabled)

    soft_limit = max_context_tokens * _SOFT_LIMIT_PERCENT // 100 if max_context_tokens else 999_999_999
    hard_limit = max_context_tokens * _HARD_LIMIT_PERCENT // 100 if max_context_tokens else 999_999_999

    for ref in mention_references[:_MENTION_MAX_FILES]:
        handler = HANDLERS.get(ref.type)
        if handler is None:
            context.parts.append(_xml_error(ref.label or ref.type, "unsupported reference"))
            continue
        await handler(ref, context)
    if unread_stored_file_ids is not None:
        unread_stored_file_ids.extend(context.unread_stored_file_ids)

    # Dropping the rest unannounced would let the model and the user take the answer for one built on every source.
    omitted = mention_references[_MENTION_MAX_FILES:]
    if omitted:
        context.parts.append(_xml_omitted(_MENTION_MAX_FILES, [_omitted_reference_name(ref, workspace_real) for ref in omitted]))
        context.warnings.append(
            ContextReferenceWarning(
                "reference_limit",
                {"limit": _MENTION_MAX_FILES, "total": len(mention_references), "skipped": len(omitted)},
            )
        )

    if not context.parts:
        return "", [], 0

    final_content = "\n\n<mentioned_files>\n" + "\n".join(context.parts) + "\n</mentioned_files>"
    total_tokens = get_token_count(final_content)

    if total_tokens > hard_limit:
        context.warnings.append(_over_budget(total_tokens, hard_limit, _HARD_LIMIT_PERCENT))
    elif total_tokens > soft_limit:
        context.warnings.append(_over_budget(total_tokens, soft_limit, _SOFT_LIMIT_PERCENT))

    return final_content, context.warnings, total_tokens


def _omitted_reference_name(ref: MentionReferenceRequest, workspace_real: str) -> str:
    """The name an unread reference gets in the notice.

    Workspace files in different folders share a basename and so a label; the relative path tells them apart.
    """
    if ref.type in _WORKSPACE_PATH_TYPES and ref.path:
        try:
            return resolve_workspace_path(workspace_real, ref.path)[1]
        except ValueError:
            return ref.path
    return ref.label or ref.path or ref.type


def _over_budget(tokens: int, limit: int, percent: int) -> ContextReferenceWarning:
    return ContextReferenceWarning("injection_over_budget", {"tokens": tokens, "limit": limit, "percent": percent})


def _inject_mentioned_files_into_query(
    query: MultimodalQuery,
    context: str,
) -> MultimodalQuery:
    """Append mentioned file context to the user query."""
    return _append_text_to_query(query, context) if context else query
