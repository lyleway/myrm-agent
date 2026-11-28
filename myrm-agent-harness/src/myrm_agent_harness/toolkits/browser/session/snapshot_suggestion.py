"""Heuristic token suggestions for large ARIA snapshots.

[INPUT]
- (none)

[OUTPUT]
- generate_snapshot_suggestion: the tip that tells the model how to make a large snapshot cheaper, or an empty string

[POS]
Heuristic token suggestions for large ARIA snapshots: a region (`selector`) and `compact` are what shrink the text;
`scope` only decides which elements get a ref, so it is never suggested for size.
"""


def generate_snapshot_suggestion(
    ref_count: int,
    estimated_tokens: int,
    current_compact: bool,
    current_selector: str,
) -> str:
    """Generate a smart optimization suggestion.

    Args:
        ref_count: Current ref count.
        estimated_tokens: Estimated token count.
        current_compact: Current compact parameter.
        current_selector: Current selector parameter.

    Returns:
        Suggestion string, or empty string when no suggestion applies.

    Note:
        Heuristic-based rules; finer-grained scoping can be combined with
        `browser_inspect` and `selector`.
    """
    if estimated_tokens > 2000 and not current_selector:
        return (
            f" Large page detected ({ref_count} refs, ~{estimated_tokens} tokens)\n"
            "→ Recommended: Use browser_inspect() to get a precise selector and snapshot only that region\n"
            "→ Quick fix: compact=True"
        )

    if ref_count > 200 and not current_compact:
        return " Optimization tip: compact=True leaves out the lines that carry no name, text or ref, so the page costs fewer tokens"

    return ""
