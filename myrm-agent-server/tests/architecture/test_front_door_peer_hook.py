"""The front door hook reaches every way the frontend is started.

``myrm-agent-frontend/scripts/front-door-peer-hook.cjs`` states the TCP peer in ``X-Forwarded-For``; a frontend started
without it hands the backend a header the visitor wrote. The desktop shell, the Python launcher and the dev server each
name the file, and the standalone output holds it only because ``next.config.ts`` lists it. This test pins them
together, so a one-sided rename or a dropped entry fails here instead of on a user's machine.
"""

from __future__ import annotations

import re

from app.core.infra.frontend_launcher.common import _FRONT_DOOR_PEER_HOOK
from tests.support.desktop_release import DESKTOP, FRONTEND, WORKFLOWS

_HOOK = "front-door-peer-hook.cjs"
_HOOK_RELATIVE = f"scripts/{_HOOK}"


def test_the_hook_is_a_checked_in_frontend_script() -> None:
    assert (FRONTEND / _HOOK_RELATIVE).is_file()


def test_the_python_launcher_preloads_the_checked_in_hook() -> None:
    assert _FRONT_DOOR_PEER_HOOK == FRONTEND / _HOOK_RELATIVE


def test_the_dev_server_preloads_the_checked_in_hook() -> None:
    source = (FRONTEND / "scripts/dev.ts").read_text(encoding="utf-8")

    assert f"path.join(__dirname, '{_HOOK}')" in source
    assert "'--require', peerHook" in source


def test_the_standalone_output_is_told_to_include_the_hook() -> None:
    config = (FRONTEND / "next.config.ts").read_text(encoding="utf-8")

    all_routes = re.search(r"'/\*':\s*\[([^\]]*)\]", config)
    assert all_routes is not None, "outputFileTracingIncludes has no entry for every route"
    assert f"'./{_HOOK_RELATIVE}'" in all_routes.group(1)


def test_the_desktop_shell_preloads_the_file_the_standalone_output_holds() -> None:
    source = (DESKTOP / "src-tauri/src/runtime/nextjs_frontend.rs").read_text(encoding="utf-8")

    assert re.search(rf'const FRONT_DOOR_PEER_HOOK: &str = "{re.escape(_HOOK_RELATIVE)}";', source)
    assert '["--require", peer_hook.as_str(), "server.js"]' in source


def test_the_release_workflow_checks_the_hook_in_the_uploaded_artifact() -> None:
    workflow = (WORKFLOWS / "desktop-release.yml").read_text(encoding="utf-8")

    assert f"myrm-agent-frontend/.next/standalone/myrm-agent-frontend/{_HOOK_RELATIVE}" in workflow
