"""Media utilities for image/video compression.

[INPUT]
- .image_compressor::ImageCompressor, image_compressor, SEND_COMPRESS_* (POS: Pure image compression utility)
- .base64_downsampler::downsample_base64_image, probe_base64_image_meta, DEFAULT_DOWNSAMPLE_* (POS: Base64 image downsampling and metadata probe)

[OUTPUT]
- ImageCompressor, image_compressor, SEND_COMPRESS_*
- downsample_base64_image, probe_base64_image_meta, DEFAULT_DOWNSAMPLE_*

[POS]
Media compression utilities package entry point.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.utils.media.base64_downsampler import (
        DEFAULT_DOWNSAMPLE_MAX_DIM,
        DEFAULT_DOWNSAMPLE_QUALITY,
        downsample_base64_image,
        probe_base64_image_meta,
    )
    from myrm_agent_harness.utils.media.image_compressor import (
        SEND_COMPRESS_MAX_DIMENSION,
        SEND_COMPRESS_QUALITY,
        SEND_COMPRESS_TRIGGER_BYTES,
        ImageCompressor,
        image_compressor,
    )

_EXPORTS: dict[str, tuple[str, str]] = {
    "DEFAULT_DOWNSAMPLE_MAX_DIM": ("myrm_agent_harness.utils.media.base64_downsampler", "DEFAULT_DOWNSAMPLE_MAX_DIM"),
    "DEFAULT_DOWNSAMPLE_QUALITY": ("myrm_agent_harness.utils.media.base64_downsampler", "DEFAULT_DOWNSAMPLE_QUALITY"),
    "ImageCompressor": ("myrm_agent_harness.utils.media.image_compressor", "ImageCompressor"),
    "SEND_COMPRESS_MAX_DIMENSION": ("myrm_agent_harness.utils.media.image_compressor", "SEND_COMPRESS_MAX_DIMENSION"),
    "SEND_COMPRESS_QUALITY": ("myrm_agent_harness.utils.media.image_compressor", "SEND_COMPRESS_QUALITY"),
    "SEND_COMPRESS_TRIGGER_BYTES": ("myrm_agent_harness.utils.media.image_compressor", "SEND_COMPRESS_TRIGGER_BYTES"),
    "downsample_base64_image": ("myrm_agent_harness.utils.media.base64_downsampler", "downsample_base64_image"),
    "image_compressor": ("myrm_agent_harness.utils.media.image_compressor", "image_compressor"),
    "probe_base64_image_meta": ("myrm_agent_harness.utils.media.base64_downsampler", "probe_base64_image_meta"),
}

__all__ = [
    "DEFAULT_DOWNSAMPLE_MAX_DIM",
    "DEFAULT_DOWNSAMPLE_QUALITY",
    "ImageCompressor",
    "SEND_COMPRESS_MAX_DIMENSION",
    "SEND_COMPRESS_QUALITY",
    "SEND_COMPRESS_TRIGGER_BYTES",
    "downsample_base64_image",
    "image_compressor",
    "probe_base64_image_meta",
]


def __getattr__(name: str) -> object:
    try:
        module_name, attr_name = _EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc

    value = getattr(import_module(module_name), attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(__all__ + [name for name in globals() if not name.startswith("_")]))
