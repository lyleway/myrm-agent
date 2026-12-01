"""Sufficiency gate for pruned pages.

[INPUT]
- utils.markdown_links::replace_markdown_links (POS: Linear-time Markdown link scan)

[OUTPUT]
- count_visible_markdown_chars: counts visible non-punctuation characters in Markdown (excluding image tags and link URLs)
- pruned_away_the_page: whether a 2xx page that shows a real amount of text lost nearly all of it to pruning

[POS]
Fallback gate in ContentPipeline. Boilerplate pruning scores link-dense blocks as navigation, so a page whose text is
mostly links (directory and index pages, front pages) can lose almost everything it shows. The gate compares what
pruning kept with what the page shows and hands the page over whole in that case, instead of reporting a page full
of text as an empty shell and escalating it to the remote fallback.
"""

from __future__ import annotations

import unicodedata

from myrm_agent_harness.utils.markdown_links import replace_markdown_links

# A page that shows fewer visible characters than this is not worth delivering whole.
_MIN_VISIBLE_CHARS = 1_500
# Pruning kept a sliver of the page when what it kept is under this share of what the page shows.
_MIN_KEPT_SHARE = 0.10


def count_visible_markdown_chars(raw_markdown: str) -> int:
    """Count visible non-punctuation, non-whitespace characters in *raw_markdown*.

    Image syntax is dropped entirely and inline links contribute only their label text,
    so long URLs or base64/image boilerplate cannot inflate the visible character count.
    """
    if not raw_markdown:
        return 0
    without_images = replace_markdown_links(
        raw_markdown, lambda _label, _target, _original: " ", image=True, label_min=0, target_min=0
    )
    text_only = replace_markdown_links(
        without_images, lambda label, _target, _original: label, label_min=0, target_min=0
    )
    count = 0
    for ch in text_only:
        if ch.isspace():
            continue
        cat = unicodedata.category(ch)
        if cat[0] in ("P", "S", "C", "Z"):
            continue
        count += 1
    return count


def pruned_away_the_page(*, status_code: int, fit_markdown: str, raw_markdown: str) -> bool:
    """True when a 2xx page that shows a real amount of text lost nearly all of it to pruning.

    The test is relative (kept against shown): a bar on the page's own size cannot tell a long article that pruning
    rightly cut down to its body from a page that pruning emptied.
    """
    if not (200 <= status_code < 300) or not raw_markdown:
        return False
    # What was kept is counted first: a page that kept enough to read skips the count of the whole page.
    kept = count_visible_markdown_chars(fit_markdown)
    if kept >= _MIN_VISIBLE_CHARS:
        return False
    shown = count_visible_markdown_chars(raw_markdown)
    return shown >= _MIN_VISIBLE_CHARS and kept < _MIN_KEPT_SHARE * shown
