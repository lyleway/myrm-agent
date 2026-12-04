"""Architecture test: runtime images carry every bundled-resource directory the server reads outside `app/`.

The server resolves its prebuilt skills, agent templates and the recommended-skills manifest relative to its own root
(`<root>/assets`). The Dockerfiles copy `app/` as a whole and little else, so an image that forgets `assets/` boots with
nothing to seed: the prebuilt skill sync returns an empty result without a log line, the agent template catalog is empty
and the Discover shelf has no entries. The expected directories come from the code's own constants, so moving a
resource keeps this test honest.
"""

from __future__ import annotations

import shlex
from pathlib import Path

import pytest

from app.core.skills.marketplace.recommended import MANIFEST_PATH
from app.core.skills.prebuilt_sync import SEEDS_DIR
from app.services.agent.template_utils import PREBUILT_AGENTS_DIR

_SERVER_ROOT = Path(__file__).resolve().parents[2]
_RUNTIME_IMAGES = (_SERVER_ROOT / "Dockerfile", _SERVER_ROOT / "docker" / "Dockerfile.official")
_IMAGE_APP_ROOT = "/app"
_BUNDLED_RESOURCES = (SEEDS_DIR, Path(PREBUILT_AGENTS_DIR), MANIFEST_PATH)
# `app/` is copied as a whole, so only a resource living in another top-level directory needs its own COPY.
_RESOURCE_ROOTS = sorted({path.relative_to(_SERVER_ROOT).parts[0] for path in _BUNDLED_RESOURCES} - {"app"})


def _context_copies(dockerfile: Path) -> list[tuple[list[str], str]]:
    """The ``(sources, destination)`` of every COPY from the build context in the last stage, which is the image shipped."""
    instructions = dockerfile.read_text().replace("\\\n", " ").splitlines()
    last_stage = max(index for index, line in enumerate(instructions) if line.upper().startswith("FROM "))
    copies: list[tuple[list[str], str]] = []
    for line in instructions[last_stage:]:
        if not line.upper().startswith("COPY "):
            continue
        arguments = shlex.split(line)[1:]
        if any(argument.startswith("--from") for argument in arguments):
            continue
        paths = [argument for argument in arguments if not argument.startswith("--")]
        copies.append((paths[:-1], paths[-1]))
    return copies


@pytest.mark.parametrize("dockerfile", _RUNTIME_IMAGES, ids=lambda path: path.name)
@pytest.mark.parametrize("resource_root", _RESOURCE_ROOTS)
def test_runtime_image_copies_the_directory_the_server_reads_bundled_resources_from(dockerfile: Path, resource_root: str) -> None:
    source = f"myrm-agent-server/{resource_root}"
    destination = f"{_IMAGE_APP_ROOT}/{resource_root}"

    assert any(source in sources and target.rstrip("/") == destination for sources, target in _context_copies(dockerfile)), (
        f"{dockerfile.name} must COPY {source} to {destination} in its runtime stage"
    )
