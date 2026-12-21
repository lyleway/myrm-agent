"""[INPUT]
- myrm_agent_harness.agent.security.path_security::safe_join_path (POS: workspace-confined path join)

[OUTPUT]
- resolve_workspace_path: a request path joined onto the workspace, with the workspace-relative name the model reads

[POS]
The one place that names a workspace reference for the model. The file and folder handlers and the omitted-references
notice all take the name from here, so a block and a notice never call one file by two names and two files that share
a basename never share a name.
"""

from __future__ import annotations

from pathlib import Path


def resolve_workspace_path(workspace_real: str, path: str) -> tuple[Path, str]:
    """Join ``path`` onto the workspace and return it with its workspace-relative POSIX name (``.`` for the root).

    Raises:
        ValueError: ``path`` is not a path, or leaves the workspace.
    """
    from myrm_agent_harness.agent.security.path_security import safe_join_path

    absolute = safe_join_path(workspace_real, path)
    return absolute, absolute.relative_to(Path(workspace_real).absolute()).as_posix()
