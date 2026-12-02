"""Streaming buffer for persistent sessions.

Prevents OOM on huge outputs, guarantees bounded memory footprint,
and provides live chunks for SSE UI updates.

[INPUT]
- core.security.redact::close_open_key (POS: Private-key rules of the redactor: every shape in which a private key reaches a text)
- executors.common.executor_utils::MAX_OUTPUT_CHARS (POS: Common utility functions for code executors: the output cap and the cut that enforces it)
- session.value_masker::ValueMasker (POS: Exact-value masking of the credentials a command was given)

[OUTPUT]
- ExecutionStreamBuffer: bounded head/tail buffer of one command's output with exit-marker detection; ``get_final_output`` hands back the whole output, or its head and tail around one notice

[POS]
Efficient byte stream buffer. Supports zero-copy boundary detection and memory-bounded head/tail retention.
An output that fits ``max_chars`` comes back whole; a longer one comes back as its head and tail around one notice
that counts the dropped middle, and the whole still fits ``max_chars``, so the cut ``ExecutionResult`` makes of
stdout leaves it alone and the count survives. A head or a tail that ends inside a private key is closed
(``close_open_key``), so the redaction after the cut masks that key alone and leaves the notice, the tail and the note
the caller appends.
With a ``ValueMasker`` the credentials of the command are hidden before the text is retained or returned, so the
final output, the tee file and the live stream, which all derive from it, never hold them.
"""

from __future__ import annotations

import codecs
from collections import deque

from myrm_agent_harness.core.security.redact import close_open_key
from myrm_agent_harness.toolkits.code_execution.executors.common.executor_utils import MAX_OUTPUT_CHARS
from myrm_agent_harness.toolkits.code_execution.session.value_masker import ValueMasker


def _drop_notice(dropped: int) -> str:
    return (
        f"\n\n[System Warning: The middle {dropped} characters of output were truncated to prevent memory overflow]\n\n"
    )


class ExecutionStreamBuffer:
    """A memory-efficient stream buffer with bounded footprint and marker detection."""

    def __init__(self, max_chars: int = MAX_OUTPUT_CHARS, head_ratio: float = 0.3, masker: ValueMasker | None = None):
        self._masker = masker
        self._max_chars = max_chars
        self._head_limit = int(max_chars * head_ratio)
        self._tail_limit = max_chars - self._head_limit

        self._head_buf: list[str] = []
        self._head_len = 0
        self._tail_buf: deque[str] = deque()
        self._tail_len = 0

        self._total_chars_seen = 0

        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self._byte_buf = bytearray()

        self.done = False
        self.exit_code = 1
        self.parse_failed = False

    def process_bytes(self, chunk: bytes, exit_marker: str, end_marker: str) -> str:
        """Process binary chunk, detecting markers and returning safe text.

        Uses bytelevel search for markers to avoid premature decoding overhead.
        """
        if self.done:
            return ""

        self._byte_buf.extend(chunk)

        exit_m_bytes = exit_marker.encode("ascii")
        end_m_bytes = end_marker.encode("ascii")

        idx_exit = self._byte_buf.find(exit_m_bytes)
        if idx_exit != -1:
            idx_end = self._byte_buf.find(end_m_bytes, idx_exit + len(exit_m_bytes))
            if idx_end != -1:
                # Both markers found
                safe_bytes = self._byte_buf[:idx_exit]
                exit_code_bytes = self._byte_buf[idx_exit + len(exit_m_bytes) : idx_end]

                try:
                    self.exit_code = int(exit_code_bytes.strip())
                except (ValueError, TypeError) as e:
                    import logging

                    logging.getLogger(__name__).error(f"Failed to parse exit code from {exit_code_bytes!r}: {e}")
                    self.exit_code = 1
                    self.parse_failed = True

                safe_text = self._mask(self._decoder.decode(safe_bytes, final=True), final=True)
                self.done = True
                self._byte_buf.clear()
                self._append_to_buffers(safe_text)
                return safe_text

        # Optimization: Return safe text that definitely does not contain a partial marker
        lookback = max(len(exit_m_bytes), len(end_m_bytes)) + 8
        limit = len(self._byte_buf) - lookback

        # We must NOT consume the exit marker if it's partially or fully present
        if idx_exit != -1:
            limit = min(limit, idx_exit)

        if limit > 0:
            safe_len = limit
            # Ensure we don't split in the middle of a multi-byte UTF-8 char
            while safe_len > 0 and (self._byte_buf[safe_len] & 0xC0) == 0x80:
                safe_len -= 1

            if safe_len > 0:
                safe_bytes = self._byte_buf[:safe_len]
                del self._byte_buf[:safe_len]
                safe_text = self._mask(self._decoder.decode(safe_bytes))
                self._append_to_buffers(safe_text)
                return safe_text

        return ""

    def _mask(self, text: str, final: bool = False) -> str:
        """Hide the command's credentials in freshly decoded text; ``final`` releases what the masker still holds."""
        if self._masker is None:
            return text
        masked = self._masker.feed(text)
        return masked + self._masker.flush() if final else masked

    def _append_to_buffers(self, text: str) -> None:
        if not text:
            return

        t_len = len(text)
        self._total_chars_seen += t_len

        # Fill head
        if self._head_len < self._head_limit:
            available = self._head_limit - self._head_len
            part = text[:available]
            self._head_buf.append(part)
            self._head_len += len(part)
            text = text[available:]
            if not text:
                return

        # Fill tail (Ring Buffer)
        self._tail_buf.append(text)
        self._tail_len += len(text)

        while self._tail_len > self._tail_limit and self._tail_buf:
            oldest = self._tail_buf.popleft()
            self._tail_len -= len(oldest)
            if self._tail_len < self._tail_limit:
                extra = self._tail_limit - self._tail_len
                if extra > 0:
                    self._tail_buf.appendleft(oldest[-extra:])
                    self._tail_len += extra

    @property
    def truncated(self) -> bool:
        """True once more output arrived than the head and the tail keep, so a middle part was dropped.

        Final after ``get_final_output``, which takes in the bytes still waiting to be decoded.
        """
        return self._total_chars_seen > self._head_len + self._tail_len

    def get_final_output(self, reserve: int = 0) -> str:
        """The output kept: whole while it fits, else its head and tail around a notice that counts the dropped middle.

        ``reserve`` is the length of text the caller appends to a cut output. It stays free, so the output and that
        text together fit ``max_chars`` and nothing downstream cuts the notice out again. An output that is not cut
        comes back whole whatever ``reserve`` is. A cut output has the private key it ends inside closed, at the head
        before the notice and at the tail before what the caller appends.
        """
        # Last attempt decode remaining bytes; a stream that ended early also releases what the masker holds
        suffix = self._decoder.decode(self._byte_buf, final=True) if self._byte_buf else ""
        self._byte_buf.clear()
        self._append_to_buffers(self._mask(suffix, final=True))

        head = "".join(self._head_buf)
        tail = "".join(self._tail_buf)
        if not self.truncated:
            return head + tail

        # The notice is longest for the largest count it can state (every character seen), so room for that one
        # always suffices. The notice takes its room from the oldest part of the tail, which the count then includes.
        # A head or tail that ends inside a private key is closed so the masking that follows leaves the notice, the
        # tail and what the caller appends alone. A closing can be longer than the text it replaces, so its room is
        # kept: the head's before the tail is sized (whether or not the tail lets it close), the tail's by dropping the
        # oldest characters of the tail, which leaves its end, and so its closing, as it was.
        closed_head = close_open_key(head)
        room = max(
            self._max_chars - reserve - max(len(head), len(closed_head)) - len(_drop_notice(self._total_chars_seen)), 0
        )
        if len(tail) > room:
            tail = tail[len(tail) - room :]
        closed_tail = close_open_key(tail)
        if len(closed_tail) > room:
            tail = tail[len(closed_tail) - room :]
            closed_tail = close_open_key(tail)
        dropped = self._total_chars_seen - len(head) - len(tail)
        return close_open_key(head, tail) + _drop_notice(dropped) + closed_tail
