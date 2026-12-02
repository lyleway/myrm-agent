"""Prefix containment of canonical paths, and the spelling a refusing comparison reads.

``is_within_boundary`` resolves both of its arguments on every call, which is the right price for a path of unknown
provenance and the wrong one for a check that runs per candidate or per typed path on text a model controls. A caller
that already holds ``os.path.realpath`` products compares them as text instead. A comparison that refuses or asks
reads both sides in the ``deny_form`` spelling, so another spelling of the same file cannot slip past it.

[INPUT]
- utils.unicode_normalize::normalize (POS: Unicode normalization in time linear in the text, the one entry for text that can come from a model)

[OUTPUT]
- is_canonical_subpath(child, parent) -> bool — whether child is parent or lies below it, both read as canonical paths
- deny_form(text) -> str — the spelling the comparisons that refuse or ask read, so that two spellings of one file meet

[POS]
Containment of paths that are already canonical — resolves nothing, so it never touches the filesystem — and the one
spelling every refusing comparison of a path or a rule pattern reads.
"""

from __future__ import annotations

import os
import platform
from functools import lru_cache

from myrm_agent_harness.utils.unicode_normalize import normalize

__all__ = ("deny_form", "is_canonical_subpath")

# The default macOS and Windows volumes ignore case: ``/users/me/.ssh`` is ``/Users/me/.ssh``. On macOS a name is
# also the same file in any canonically equivalent spelling (``é`` as one character or as ``e`` and an accent).
# On a case-sensitive volume folding errs toward refusing, never toward allowing.
_FOLDS_CASE = platform.system() in {"Darwin", "Windows"}

# The permission engine reads every rule pattern and the target of a call in this form on each evaluation, and the
# dangerous roots on each path check. Those texts are short and repeat, so their forms are kept; a longer text is
# folded each time, which stops a long typed text from filling the memo.
_MEMO_MAX_CHARS = 512


def _fold(text: str) -> str:
    return normalize("NFC", normalize("NFD", text).casefold())


_fold_short = lru_cache(maxsize=2048)(_fold)


def deny_form(text: str) -> str:
    """*text* in the spelling a comparison that refuses or asks reads, where the host's volumes ignore case.

    Both sides of such a comparison go through here, a path and a rule pattern alike, so a rule that guards
    ``~/.ssh`` also covers ``~/.SSH`` and a name typed in decomposed form. The text is decomposed before it is
    case-folded, which makes canonically equivalent spellings and letter case meet, and recomposed afterwards, which
    keeps a character class in a pattern (``[é]``) the one character it names. Elsewhere the text comes back unchanged.

    Only the side that refuses or asks uses this. A rule that allows, a workspace and an access root compare exactly:
    a respelling may narrow what runs, never widen it, and on a case-sensitive volume two folders that differ in case
    are two folders.
    """
    if not _FOLDS_CASE:
        return text
    return _fold_short(text) if len(text) <= _MEMO_MAX_CHARS else _fold(text)


def is_canonical_subpath(child: str, parent: str) -> bool:
    """Whether *child* is *parent* or lies below it, judged on the text of two canonical paths.

    Both arguments must be products of ``os.path.realpath``: absolute, every link followed, no dot segments. The
    comparison is a prefix test on whole segments, so ``/ws2`` is not inside ``/ws``. Nothing is resolved here; a
    caller that cannot vouch for both sides uses ``is_within_boundary``.

    An empty side is never a boundary and never a member. ``is_within_boundary`` reads the empty string as the working
    directory, so it answers true for ``("", "/")`` and ``("", "")``; a check on a missing value must not inherit that.

    Letter case follows the host: ``os.path.normcase`` folds it where the default volumes ignore case (Windows) and
    leaves it alone elsewhere.
    """
    if not child or not parent:
        return False
    child_key = os.path.normcase(child)
    parent_key = os.path.normcase(parent).rstrip(os.sep)
    return child_key == parent_key or child_key.startswith(parent_key + os.sep)
