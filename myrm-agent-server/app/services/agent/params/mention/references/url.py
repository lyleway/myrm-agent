"""[INPUT]
- ..context::MentionContext (POS: per-turn accumulation state, including whether the agent can fetch pages)
- ..xml (POS: XML fragment primitives)

[OUTPUT]
- url_part: @url handler

[POS]
URL @ references. The page is never fetched while the user message is built: that fetch would sit outside everything
that guards web_fetch_tool (the user's network blocklist, the net_fetch capability, the untrusted-data boundary around
page text, taint tracking) and would put page text into the user's own turn. The fragment hands the model the URL and
points it at that tool; an agent without the tool gets an explicit error fragment, so a page nobody read is never taken
for read.
"""

from __future__ import annotations

from ...models import MentionReferenceRequest
from ..context import MentionContext
from ..xml import _xml_error, _xml_metadata


async def url_part(ref: MentionReferenceRequest, ctx: MentionContext) -> None:
    url = ref.url or ref.path or ""
    if not url:
        ctx.parts.append(_xml_error(ref.label or "@url", "missing url"))
        return
    display_path = ref.label or f"@url:{url}"
    if not ctx.web_fetch_enabled:
        ctx.parts.append(
            _xml_error(
                display_path,
                f"web_fetch_tool is disabled for this agent, so {url} was not read. "
                "Tell the user it was not read; do not answer as if you had read it.",
            )
        )
        return
    ctx.parts.append(
        _xml_metadata(
            display_path,
            "url",
            f"The user referenced this URL: {url}\n"
            "The page itself is not included in this message. "
            "Read it with web_fetch_tool before answering anything that depends on it.",
        )
    )
