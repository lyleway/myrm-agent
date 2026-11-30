"""Prefix containment of canonical paths — the comparison behind the hot boundary checks.

``is_within_boundary`` resolves both of its arguments on every call, which is the right price for a path of unknown
provenance and the wrong one for a check that runs per candidate or per typed path on text a model controls. A caller
that already holds ``os.path.realpath`` products compares them as text instead.

[INPUT]
- (none — stdlib only: os)

[OUTPUT]
- is_canonical_subpath(child, parent) -> bool — whether child is parent or lies below it, both read as canonical paths

[POS]
Containment of paths that are already canonical — resolves nothing, so it never touches the filesystem.
"""

from __future__ import annotations

import os

__all__ = ("is_canonical_subpath",)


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
