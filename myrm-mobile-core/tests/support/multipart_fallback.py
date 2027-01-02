"""Minimal python-multipart-compatible fallback for the core CI's minimal test environment.

FastAPI/Starlette's real ``Form(...)`` / ``UploadFile`` pipeline depends on the optional ``python-multipart`` package.
The Mobile core CI venv intentionally installs only FastAPI/Uvicorn/pydantic-settings/cryptography/PyNaCl, so when
``python_multipart`` is absent this module registers a small API-compatible parser around the standard multipart
wire format. FastAPI still performs its real dependency resolution, ``UploadFile`` spooling and 422 validation; only
the low-level byte parser is supplied.
"""

from __future__ import annotations

import sys
import types
from collections.abc import Callable
from typing import Any


class FormParserError(Exception):
    """Malformed multipart/urlencoded input, mirroring python_multipart.exceptions.FormParserError."""


def parse_options_header(value: str | bytes | None) -> tuple[bytes, dict[bytes, bytes]]:
    if value is None:
        return b"", {}
    text = value.decode("latin-1") if isinstance(value, bytes) else str(value)
    parts: list[str] = []
    current: list[str] = []
    quoted = False
    escaped = False
    for char in text:
        if escaped:
            current.append(char)
            escaped = False
        elif char == "\\" and quoted:
            current.append(char)
            escaped = True
        elif char == '"':
            current.append(char)
            quoted = not quoted
        elif char == ";" and not quoted:
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
    parts.append("".join(current))
    main = parts[0].strip().lower().encode("latin-1")
    options: dict[bytes, bytes] = {}
    for item in parts[1:]:
        if "=" not in item:
            continue
        name, raw_value = item.split("=", 1)
        name_bytes = name.strip().lower().encode("latin-1")
        raw_value = raw_value.strip()
        if len(raw_value) >= 2 and raw_value[0] == '"' and raw_value[-1] == '"':
            raw_value = raw_value[1:-1]
            unescaped: list[str] = []
            skip = False
            for char in raw_value:
                if skip:
                    unescaped.append(char)
                    skip = False
                elif char == "\\":
                    skip = True
                else:
                    unescaped.append(char)
            raw_value = "".join(unescaped)
        options[name_bytes] = raw_value.encode("latin-1")
    return main, options


class MultipartParser:
    def __init__(self, boundary: bytes | str, callbacks: dict[str, Callable[..., Any]]) -> None:
        self.boundary = boundary.encode("latin-1") if isinstance(boundary, str) else boundary
        if not self.boundary:
            raise FormParserError("empty multipart boundary")
        self.callbacks = callbacks
        self.buffer = bytearray()
        self._started = False
        self._in_headers = False
        self._in_data = False
        self._finished = False

    def _emit(self, name: str, *args: Any) -> None:
        callback = self.callbacks.get(name)
        if callback is not None:
            callback(*args)

    def write(self, chunk: bytes) -> None:
        if self._finished:
            if chunk:
                raise FormParserError("data after final boundary")
            return
        self.buffer.extend(chunk)
        self._drain()

    def finalize(self) -> None:
        if not self._finished:
            self._drain()
        if not self._finished:
            raise FormParserError("multipart body ended before the final boundary")

    def _drain(self) -> None:
        delimiter = b"--" + self.boundary
        while True:
            if not self._started:
                if not self._in_headers and not self._in_data:
                    if len(self.buffer) < len(delimiter) + 2:
                        return
                    if not self.buffer.startswith(delimiter):
                        index = self.buffer.find(delimiter)
                        if index < 0:
                            return
                        del self.buffer[:index]
                    del self.buffer[: len(delimiter)]
                    if self.buffer.startswith(b"--"):
                        del self.buffer[:2]
                        if self.buffer.startswith(b"\r\n"):
                            del self.buffer[:2]
                        self._finished = True
                        self._emit("on_end")
                        return
                    if self.buffer.startswith(b"\r\n"):
                        del self.buffer[:2]
                    elif self.buffer.startswith(b"\n"):
                        del self.buffer[:1]
                    else:
                        if len(self.buffer) < 2:
                            return
                        raise FormParserError("malformed multipart boundary line")
                    self._emit("on_part_begin")
                    self._started = True
                    self._in_headers = True
            if self._in_headers:
                separator = self.buffer.find(b"\r\n\r\n")
                sep_length = 4
                if separator < 0:
                    separator = self.buffer.find(b"\n\n")
                    sep_length = 2
                if separator < 0:
                    return
                header_bytes = bytes(self.buffer[:separator])
                del self.buffer[: separator + sep_length]
                self._emit_headers(header_bytes)
                self._emit("on_headers_finished")
                self._in_headers = False
                self._in_data = True
            if self._in_data:
                marker = b"\r\n" + delimiter
                index = self.buffer.find(marker)
                if index < 0:
                    alt = b"\n" + delimiter
                    index = self.buffer.find(alt)
                    marker = alt
                if index < 0:
                    return
                data = bytes(self.buffer[:index])
                del self.buffer[: index + len(marker)]
                if data:
                    self._emit("on_part_data", data, 0, len(data))
                self._emit("on_part_end")
                self._started = False
                self._in_data = False
                if self.buffer.startswith(b"--"):
                    del self.buffer[:2]
                    if self.buffer.startswith(b"\r\n"):
                        del self.buffer[:2]
                    self._finished = True
                    self._emit("on_end")
                    return
                if self.buffer.startswith(b"\r\n"):
                    del self.buffer[:2]
                elif self.buffer.startswith(b"\n"):
                    del self.buffer[:1]
                else:
                    if len(self.buffer) < 2:
                        return
                    raise FormParserError("malformed multipart boundary line")
                self._emit("on_part_begin")
                self._started = True
                self._in_headers = True
                continue
            return

    def _emit_headers(self, header_bytes: bytes) -> None:
        for line in header_bytes.splitlines():
            if not line:
                continue
            if b":" not in line:
                raise FormParserError("malformed multipart header")
            name, value = line.split(b":", 1)
            self._emit("on_header_field", name, 0, len(name))
            value = value.strip()
            self._emit("on_header_value", value, 0, len(value))
            self._emit("on_header_end")


class QuerystringParser:
    def __init__(self, callbacks: dict[str, Callable[..., Any]]) -> None:
        self.callbacks = callbacks
        self.buffer = bytearray()
        self._finished = False

    def _emit(self, name: str, *args: Any) -> None:
        callback = self.callbacks.get(name)
        if callback is not None:
            callback(*args)

    def write(self, chunk: bytes) -> None:
        if not self._finished:
            self.buffer.extend(chunk)

    def finalize(self) -> None:
        if self._finished:
            return
        self._finished = True
        from urllib.parse import parse_qsl

        payload = bytes(self.buffer).decode("latin-1")
        for name, value in parse_qsl(payload, keep_blank_values=True):
            name_bytes = name.encode("latin-1")
            value_bytes = value.encode("latin-1")
            self._emit("on_field_start")
            self._emit("on_field_name", name_bytes, 0, len(name_bytes))
            self._emit("on_field_data", value_bytes, 0, len(value_bytes))
            self._emit("on_field_end")


def install_if_missing() -> None:
    """Register the compatibility module when the optional python-multipart package is absent."""
    try:
        import python_multipart  # noqa: F401
        return
    except ModuleNotFoundError:
        pass
    package = types.ModuleType("python_multipart")
    package.__version__ = "0.0.20"
    package.MultipartParser = MultipartParser
    package.QuerystringParser = QuerystringParser
    package.parse_options_header = parse_options_header
    multipart_module = types.ModuleType("python_multipart.multipart")
    multipart_module.MultipartParser = MultipartParser
    multipart_module.QuerystringParser = QuerystringParser
    multipart_module.parse_options_header = parse_options_header
    exceptions_module = types.ModuleType("python_multipart.exceptions")
    exceptions_module.FormParserError = FormParserError
    package.multipart = multipart_module
    package.exceptions = exceptions_module
    sys.modules["python_multipart"] = package
    sys.modules["python_multipart.multipart"] = multipart_module
    sys.modules["python_multipart.exceptions"] = exceptions_module
