"""Internal helpers for video generation — validation, moderation detection, truncation.

[OUTPUT]
- moderation_block: Recognize a provider's content-safety refusal and describe it as a ModerationBlockedError
- safe_truncate: Truncate long error messages with indicator
- validate_video_content: Magic-bytes validation to reject non-video responses

[POS]
Used by generator.py for failure classification, error formatting, and content validation.
"""

from __future__ import annotations

from myrm_agent_harness.utils.mime_types import is_video_content

from .models import ModerationBlockedError, VideoGenerationError

_ERROR_MSG_MAX_LEN = 500

# A 422 whose message carries any of these is a safety refusal; these words alone are too common elsewhere to decide.
_SAFETY_KEYWORDS = (
    "content_filter",
    "moderation",
    "sensitive",
    "safety",
    "policy",
    "violation",
    "nsfw",
    "copyright",
)
# Phrases specific enough to decide on their own whatever the status code.
_DEFINITE_BLOCK_KEYWORDS = ("content_filter", "moderation", "sensitive content", "safety policy", "nsfw")


def moderation_block(exc: BaseException, *, latency_ms: float) -> ModerationBlockedError | None:
    """The ModerationBlockedError describing ``exc`` when a provider refused the content for safety reasons, else None."""
    msg_lower = str(exc).lower()
    is_422 = getattr(exc, "status_code", None) == 422 or getattr(exc, "code", None) == 422
    blocked = (
        isinstance(exc, ModerationBlockedError)
        or (is_422 and any(keyword in msg_lower for keyword in _SAFETY_KEYWORDS))
        or any(keyword in msg_lower for keyword in _DEFINITE_BLOCK_KEYWORDS)
    )
    if not blocked:
        return None
    reason = "Content safety or moderation policy violation"
    if "nsfw" in msg_lower:
        reason = "Content flagged for NSFW safety policy violation"
    elif "copyright" in msg_lower:
        reason = "Content flagged for potential copyright or IP violation"
    return ModerationBlockedError(
        safe_truncate(f"Video generation rejected by safety filter: {exc}"),
        violation_reason=reason,
        latency_ms=latency_ms,
    )


def safe_truncate(msg: str, max_len: int = _ERROR_MSG_MAX_LEN) -> str:
    """Truncate message to max_len, appending '... [truncated]' if shortened."""
    if len(msg) <= max_len:
        return msg
    return msg[:max_len] + "... [truncated]"


def validate_video_content(
    data: bytes,
    provider_id: str,
    model_id: str,
) -> None:
    """Validate video data via magic bytes to catch non-video responses."""
    if not is_video_content(data):
        head_hex = data[:16].hex(" ")
        raise VideoGenerationError(
            f"Invalid video content from {provider_id}/{model_id}: {len(data)} bytes, "
            f"unrecognized format (header: {head_hex})"
        )
