"""Shapes of Google's Gemini Omni exchange, copied from Google's own documents.

[POS]
The enumerations, answers and error bodies the Google video provider tests are built on. Each constant names the
document it was copied from, so test data can be checked against Google's text and not against the adapter under test.

Sources:
- OpenAPI: the Interactions API reference, https://aistudio.google.com/api-reference/interactions.openapi.json
  (schemas ``VideoResponseFormat``, ``ImageContent``, ``Interaction``, ``ModelOutputStep``, ``VideoContent``, ``Error``)
- Discovery: the Generative Language API ``v1beta`` discovery document (schemas ``File`` and ``Status``)
- Notebook: the "Get started with Gemini Omni" notebook, whose URI delivery cell prints the address of a generated
  video (``.../v1beta/files/mwbiec5quubp:download?alt=media``)
"""

from __future__ import annotations

# OpenAPI ``VideoResponseFormat``: delivery, aspect_ratio and resolution enums.
OFFICIAL_DELIVERIES = ("inline", "uri")
OFFICIAL_ASPECT_RATIOS = ("16:9", "9:16")
OFFICIAL_RESOLUTIONS = ("360p", "720p", "1080p", "4k")
# The Omni notebook, "Resolution and duration controls": duration ``"3s"`` to ``"15s"`` in 1-second increments;
# the OpenAPI types ``duration`` as a ``google-duration``.
OFFICIAL_DURATION_SECONDS = tuple(range(3, 16))
# OpenAPI ``ImageContent.mime_type``.
OFFICIAL_IMAGE_MIME_TYPES = (
    "image/png",
    "image/jpeg",
    "image/webp",
    "image/heic",
    "image/heif",
    "image/gif",
    "image/bmp",
    "image/tiff",
)
# OpenAPI ``Interaction.status``.
OFFICIAL_INTERACTION_STATUSES = (
    "in_progress",
    "requires_action",
    "completed",
    "failed",
    "cancelled",
    "incomplete",
    "budget_exceeded",
    "requires_continuation",
)
# Discovery ``File.state``.
OFFICIAL_FILE_STATES = ("STATE_UNSPECIFIED", "PROCESSING", "ACTIVE", "FAILED")

API_ROOT = "https://generativelanguage.googleapis.com/v1beta"
# The file of the notebook's printed address.
SAMPLE_FILE_ID = "mwbiec5quubp"
FILE_URL = f"{API_ROOT}/files/{SAMPLE_FILE_ID}"
SAMPLE_VIDEO_URI = f"{FILE_URL}:download?alt=media"
# The interaction id of the OpenAPI response examples.
SAMPLE_INTERACTION_ID = "v1_ChdPU0F4YWFtNkFwS2kxZThQZ05lbXdROBIXT1NBeGFhbTZBcEtpMWU4UGdOZW13UTg"


def completed_interaction(
    content: list[dict[str, object]] | None = None, *, status: str = "completed"
) -> dict[str, object]:
    """An ``Interaction`` as the OpenAPI examples show one, holding ``content`` (by default the sample video)."""
    video: dict[str, object] = {"type": "video", "uri": SAMPLE_VIDEO_URI, "mime_type": "video/mp4"}
    return {
        "id": SAMPLE_INTERACTION_ID,
        "object": "interaction",
        "status": status,
        "created": "2025-11-26T12:22:47Z",
        "updated": "2025-11-26T12:22:47Z",
        "model": "gemini-omni-1.2-flash",
        "steps": [{"type": "model_output", "content": [video] if content is None else content}],
    }


def file_resource(state: str, **fields: object) -> dict[str, object]:
    """The Files API ``File`` of the sample video in ``state``."""
    return {
        "name": f"files/{SAMPLE_FILE_ID}",
        "mimeType": "video/mp4",
        "source": "GENERATED",
        "uri": FILE_URL,
        "state": state,
        **fields,
    }


def openapi_error(message: str) -> dict[str, object]:
    """An error body as the OpenAPI ``4XX`` and ``5XX`` responses give it: ``error`` is an ``Error`` object.

    The schema types ``code`` as a string that identifies the error type, without giving values.
    """
    return {"error": {"code": "test-error-code", "message": message}}


def status_error(code: int, message: str) -> dict[str, object]:
    """An error body as the discovery ``Status`` schema describes it: an integer ``code``, a ``message``, ``details``."""
    return {"error": {"code": code, "message": message, "details": []}}
