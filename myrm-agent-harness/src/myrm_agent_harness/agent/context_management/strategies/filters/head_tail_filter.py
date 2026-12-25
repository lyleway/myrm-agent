"""首尾预览过滤器

[INPUT]
- base::BaseFilter, FilterContext, FilterResult, generate_smart_read_suggestions (POS: 过滤器基类、数据结构和读取建议)
- utils.text_utils::get_token_count, smart_truncate (POS: Token 计数与按行对齐的头尾截断)

[OUTPUT]
- HEAD_TAIL_MAX_CHARS: 首尾预览的字符上限
- HeadTailFilter: 首尾预览过滤器（原样保留首尾行，确定性、不调用模型）

[POS]
Head/tail preview filter. Cuts a tool result without structure worth extracting (a grep/glob listing, a web page, Markdown, plain text) down to its real first and last lines: the model reads the tool's own words, and the omitted middle stays readable from the saved copy.

"""

from myrm_agent_harness.utils.text_utils import get_token_count, smart_truncate

from .base import BaseFilter, FilterContext, FilterResult, generate_smart_read_suggestions

# About 1k tokens: enough lines to act on, and a small share of the size that triggers filtering.
HEAD_TAIL_MAX_CHARS = 3000

_PREVIEW_NOTICE = (
    "Preview only: the first and last lines are shown verbatim and the middle is omitted; "
    "a [Truncated: ...] marker shows where it was cut."
)


class HeadTailFilter(BaseFilter):
    """Keeps the first and last lines exactly as returned; a marker shows where the middle was cut."""

    async def filter(self, context: FilterContext) -> FilterResult:
        total_lines = len(context.content.splitlines())
        return FilterResult(
            file_path=context.file_path,
            content_type=context.content_type,
            total_lines=total_lines,
            total_chars=len(context.content),
            estimated_tokens=get_token_count(context.content),
            summary=_PREVIEW_NOTICE,
            structure_overview=smart_truncate(context.content, HEAD_TAIL_MAX_CHARS),
            read_suggestions=generate_smart_read_suggestions(context.file_path, total_lines, context.content_type),
        )
