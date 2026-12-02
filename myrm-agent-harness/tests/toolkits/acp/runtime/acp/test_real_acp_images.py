"""A real Gemini, Qwen or OpenCode, driven over ACP, hands the model an attached image as it is, wherever the file is kept.

The host sends the image as a base64 block in ``session/prompt``; what the agent sends the model is read from the scripted
model, which keeps every request. The file sits outside the working folder, so nothing here depends on the agent reading
it with a file tool of its own. Qwen passes an image on only to a model it knows takes images, so it runs with the name of
one. Run with ``-m integration``. An agent that is not installed skips its tests, unless ``MYRM_CONTRACT_REQUIRE_CLIS``
names it. No login and no real model are involved.
"""

from __future__ import annotations

import base64
import json
import struct
import zlib
from pathlib import Path

import pytest

from ._fakes import run_turn
from ._real_agents import OPENCODE, SCRIPTED_AGENTS, scripted_agent, scripted_pool

pytestmark = pytest.mark.integration

_SIDE = 64
# The scripted model answers to any name, so the one Qwen is given is one it knows takes images.
_MODEL_NAME = {"qwen": {"OPENAI_MODEL": "qwen3-vl-plus"}}


def _chunk(kind: bytes, data: bytes) -> bytes:
    body = kind + data
    return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))


def _png() -> bytes:
    """A small RGB image the agents decode without complaint (one with garbage inside the signature they drop)."""
    row = b"\x00" + bytes((x * 4) % 256 for x in range(_SIDE)) * 3
    header = struct.pack(">IIBBBBB", _SIDE, _SIDE, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", zlib.compress(row * _SIDE))
        + _chunk(b"IEND", b"")
    )


@pytest.mark.parametrize("agent", [*sorted(SCRIPTED_AGENTS), OPENCODE])
async def test_an_image_kept_outside_the_working_folder_reaches_the_model_unchanged(agent: str, tmp_path: Path) -> None:
    workspace = tmp_path / "work"
    kept = tmp_path / "kept"
    home = tmp_path / "home"
    for folder in (workspace, kept, home):
        folder.mkdir()
    image = kept / "shot.png"
    image.write_bytes(_png())

    async with scripted_agent(agent).api(final_text="seen") as api:
        pool = scripted_pool(agent, api, home, extra_env=_MODEL_NAME.get(agent))
        try:
            text, _ = await run_turn(
                pool, [str(image)], workspace=workspace, prompt="what is in the picture?", agent=agent
            )
        finally:
            await pool.close_all()

    assert text == "seen"
    # The bytes of the file, as the agent sends them to the model: inline data, a data URL, whatever its API takes.
    assert base64.b64encode(image.read_bytes()).decode() in json.dumps(api.requests)
