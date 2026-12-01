"""The web app's own phone-side code, bundled the way a browser loads it.

[INPUT]
- bun and node (POS: bundle the web app's TypeScript and generate the locale files it imports)
- myrm-agent-frontend sources (POS: the E2EE client, the pair-token storage and the pairing service a phone page calls)

[OUTPUT]
- phone_page: the HTML of a ``/mobile`` page that carries those modules on ``window.__phone``

[POS]
Test-only. A server test that wants the real client (the one that runs on a phone) instead of a Python rewrite of it
serves this page from its local WebUI stand-in and drives it with a real Chromium.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

FRONTEND = Path(__file__).resolve().parents[3] / "myrm-agent-frontend"
_LOCALES_MANIFEST = FRONTEND / "locales" / "namespaces" / "manifest.json"

_ENTRY = """\
import { getMobilePairToken, refreshMobilePairToken, storeMobilePairToken } from '@/lib/mobileRemote';
import { remoteAccessService } from '@/services/remoteAccess';

(window as unknown as { __phone: unknown }).__phone = {
  getMobilePairToken,
  refreshMobilePairToken,
  remoteAccessService,
  storeMobilePairToken,
};
"""

# The pages read their deploy mode from the build environment; "local" makes them call the server that served them.
_HEAD = (
    '<!doctype html><html><head><meta charset="utf-8"><title>mobile</title></head><body>'
    '<script>window.process = { env: { NEXT_PUBLIC_DEPLOY_MODE: "local" } };</script><script>'
)
_TAIL = "</script></body></html>"


def _run(command: list[str]) -> None:
    """Run a build step in the web app's directory; a failure shows what the step said."""
    try:
        subprocess.run(command, cwd=FRONTEND, check=True, capture_output=True, text=True, timeout=120)
    except subprocess.CalledProcessError as error:
        pytest.fail(f"`{' '.join(command)}` failed:\n{error.stdout}\n{error.stderr}", pytrace=False)


def phone_page(workdir: Path) -> str:
    """Bundle the phone-side modules into one page; skip the calling test when the toolchain is not installed."""
    if shutil.which("bun") is None or shutil.which("node") is None:
        pytest.skip("bun and node are needed to bundle the web app's phone-side code")
    if not (FRONTEND / "node_modules").is_dir():
        pytest.skip("the web app's dependencies are not installed (run `bun install` in myrm-agent-frontend)")
    if not _LOCALES_MANIFEST.is_file():
        # The pairing service imports the generated per-namespace locale files, which are not checked in.
        _run(["node", "scripts/split-locale-namespaces.mjs"])

    entry, bundle = workdir / "entry.ts", workdir / "phone.js"
    entry.write_text(_ENTRY, encoding="utf-8")
    _run(
        ["bun", "build", str(entry), "--target=browser", "--outfile", str(bundle)]
        + ["--tsconfig-override", str(FRONTEND / "tsconfig.json")]
    )
    # A literal "</script" inside the bundle would close the element early.
    return _HEAD + bundle.read_text(encoding="utf-8").replace("</script", "<\\/script") + _TAIL
