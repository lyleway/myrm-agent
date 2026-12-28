"""[INPUT]
- xml.sax.saxutils::escape / quoteattr (POS: XML attribute and body escaping)

[OUTPUT]
- _xml_part / _xml_metadata / _xml_error: the three `<mentioned_file>` fragment shapes
- _xml_omitted: the `<omitted_references>` fragment naming the references a message carried past its limit and telling the model to report them as unread; when more were omitted than it names, the notice also states the total and how many are listed
- _format_size / _can_inline: the inline budget every reference handler shares
- _MENTION_MAX_INLINE_BYTES / _MENTION_MAX_TOTAL_BYTES / _MENTION_OMITTED_LABELS_SHOWN / _LINE_RANGE_HINT: the budget
  constants, and the sentence that tells the model how to read the part of a text file the budget left out

[POS]
Presentation primitives of the @-mention subsystem. Every handler emits one of these fragments, so
the prompt format and the byte budget have exactly one definition.
"""

from __future__ import annotations

from xml.sax.saxutils import escape, quoteattr

_MENTION_MAX_INLINE_BYTES = 100 * 1024  # 100KB per file
_MENTION_MAX_TOTAL_BYTES = 500 * 1024  # 500KB total
_MENTION_OMITTED_LABELS_SHOWN = 20  # bounds the block's size; names past it are covered by the total the notice states
_LINE_RANGE_HINT = "use file_read_tool with a line range (path:start-end) to read part of it"


def _format_size(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes}B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f}KB"
    return f"{size_bytes / (1024 * 1024):.1f}MB"


def _can_inline(content_bytes: int, current_total_bytes: int) -> bool:
    return content_bytes <= _MENTION_MAX_INLINE_BYTES and current_total_bytes + content_bytes <= _MENTION_MAX_TOTAL_BYTES


def _xml_part(path: str, part_type: str, content: str) -> str:
    return f"<mentioned_file path={quoteattr(path)} type={quoteattr(part_type)}>\n{escape(content)}\n</mentioned_file>"


def _xml_metadata(path: str, part_type: str, message: str) -> str:
    return f"<mentioned_file path={quoteattr(path)} type={quoteattr(part_type)}>{escape(message)}</mentioned_file>"


def _xml_error(path: str, message: str) -> str:
    return f"<mentioned_file path={quoteattr(path)} error={quoteattr(message)}/>"


def _xml_omitted(limit: int, labels: list[str]) -> str:
    listed = labels[:_MENTION_OMITTED_LABELS_SHOWN]
    # The model reads the block as data: given only the names it rarely says that those references went unread, and it
    # usually reports the names it can see rather than the `omitted` attribute, so a list that stops short needs the
    # total in the sentence.
    if len(labels) > len(listed):
        notice = (
            f"{len(labels)} references were not read because a message carries at most {limit}; "
            f"only the first {len(listed)} are listed below. "
            "Tell the user how many were skipped and which of them are listed, and do not answer as if they had been included."
        )
    else:
        notice = (
            f"These references were not read because a message carries at most {limit}. "
            "Tell the user which of them were skipped and do not answer as if they had been included."
        )
    names = "\n".join(escape(label) for label in listed)
    return f'<omitted_references limit="{limit}" omitted="{len(labels)}">\n{notice}\n{names}\n</omitted_references>'
