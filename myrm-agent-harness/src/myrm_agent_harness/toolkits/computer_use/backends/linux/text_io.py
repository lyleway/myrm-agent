"""Linux X11 text entry — reliable typing for ASCII and any other script.

[INPUT]
- (none: commands run through callables the backend hands in, so display and cancellation handling stay in one place)

[OUTPUT]
- X11TextInput: enter(text) types pure-ASCII text as key events and pastes any text with a non-ASCII character through the clipboard
- RunCmd, RunInput, StartCmd: the command-runner shapes X11TextInput relies on

[POS]
Text bridge of the Linux backend. xdotool synthesizes a non-ASCII character by remapping a spare keycode
per character, and the application can read that key event before the remap lands, so a character drops or
turns into another one; the clipboard path delivers the whole text in one keystroke and restores the
user's clipboard once the application has read the text. ASCII keeps the key-event path because it needs
neither xclip nor a clipboard.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
from collections import deque
from collections.abc import Awaitable, Callable
from typing import Protocol

logger = logging.getLogger(__name__)

# A stuck clipboard owner makes `xclip -o` block forever; healthy owners answer in milliseconds.
_CLIPBOARD_READ_TIMEOUT_S = 3.0
# The least pause between Ctrl+V and the clipboard restore, whatever the owner has reported by then.
_PASTE_SETTLE_S = 0.1
# The application reads the clipboard when it gets to handle Ctrl+V, which on a loaded machine can be long after the
# key event; restoring before that read hands it the user's old clipboard. This bounds the wait for a window that
# never reads (it ignores Ctrl+V).
_PASTE_READ_TIMEOUT_S = 2.0
# xclip owns the clipboard within milliseconds; the bound only catches a start that hangs.
_OWNER_READY_TIMEOUT_S = 5.0
# The restoring xclip returns when its parent exits, but its forked child takes the clipboard only once it gets to run,
# which on a loaded machine can be long after: a takeover that late would land in the middle of the next paste. The
# paste owner exits when it loses the clipboard, so waiting for that confirms the original is back; this bounds the
# wait when it never is.
_RESTORE_CONFIRM_TIMEOUT_S = 2.0
# `-quiet` keeps xclip in the foreground, where it reports what it serves on stderr.
_OWNER_CMD = "xclip -selection clipboard -quiet"
# "number 1" once xclip owns the clipboard, then "number N+1" after the N-th read it has answered. A TARGETS probe, the
# first thing toolkits and clipboard managers ask, is not a read and does not advance the count.
_OWNER_STATUS = re.compile(r"Waiting for selection request(?:s, Control-C to quit| number (\d+))")
_STDERR_TAIL_LINES = 3


class RunCmd(Protocol):
    """Run a command and return (stdout, stderr, exit code); `timeout` kills it and reports exit 124."""

    def __call__(
        self, cmd: str, stdin: str | None = None, timeout: float | None = None, *, capture: bool = True
    ) -> Awaitable[tuple[str, str, int]]: ...


class RunInput(Protocol):
    """Run a command and raise RuntimeError when it exits non-zero."""

    def __call__(self, cmd: str, stdin: str | None = None, *, capture: bool = True) -> Awaitable[None]: ...


class StartCmd(Protocol):
    """Start a command that keeps running: `stdin` is written and closed, stderr is piped; the caller must stop it."""

    def __call__(self, cmd: str, stdin: str) -> Awaitable[asyncio.subprocess.Process]: ...


class _ClipboardOwner:
    """A foreground xclip holding the clipboard, counting the content reads it has answered."""

    def __init__(self, process: asyncio.subprocess.Process) -> None:
        self._process = process
        self._answered: int | None = None  # None until xclip reports that it owns the clipboard
        self._ended = False  # stderr closed: xclip exited, typically because another owner replaced it
        self._stderr_tail: deque[str] = deque(maxlen=_STDERR_TAIL_LINES)
        self._changed = asyncio.Event()
        self._reader = asyncio.create_task(self._read_status())

    @property
    def answered(self) -> int:
        """Content reads answered so far."""
        return self._answered or 0

    async def _read_status(self) -> None:
        assert self._process.stderr is not None  # piped by StartCmd
        try:
            async for raw in self._process.stderr:
                line = raw.decode(errors="replace").strip()
                status = _OWNER_STATUS.fullmatch(line)
                if status is None:
                    if line:
                        self._stderr_tail.append(line)
                elif status[1] is not None:
                    self._answered = int(status[1]) - 1
                self._changed.set()
        finally:
            self._ended = True
            self._changed.set()

    async def _wait_until(self, done: Callable[[], bool], timeout: float) -> bool:
        """Wait until `done()` holds, re-checking whenever xclip reports; False when `timeout` runs out first."""
        try:
            async with asyncio.timeout(timeout):
                while not done():
                    self._changed.clear()
                    await self._changed.wait()
        except TimeoutError:
            return False
        return True

    async def wait_owned(self, timeout: float) -> None:
        """Wait until xclip owns the clipboard; raises RuntimeError when it fails to or takes too long."""
        await self._wait_until(lambda: self._answered is not None or self._ended, timeout)
        if self._answered is not None:
            return
        if self._ended:
            detail = f": {'; '.join(self._stderr_tail)}" if self._stderr_tail else ""
            raise RuntimeError(f"xclip failed (exit {await self._process.wait()}){detail}")
        raise RuntimeError(f"xclip did not take the clipboard within {timeout:g}s")

    async def wait_for_read(self, after: int, timeout: float) -> bool:
        """Wait until more than `after` reads have been answered; False when `timeout` runs out first.

        Also true once another owner has replaced xclip: a clipboard manager then serves the reads, out of sight.
        """
        return await self._wait_until(lambda: self.answered > after or self._ended, timeout)

    async def wait_ended(self, timeout: float) -> bool:
        """Wait until xclip has lost the clipboard to another owner; False when `timeout` runs out first."""
        return await self._wait_until(lambda: self._ended, timeout)

    async def stop(self) -> None:
        """Stop xclip, which would otherwise keep serving the text, and reap it."""
        with contextlib.suppress(ProcessLookupError):
            self._process.kill()
        await self._process.wait()
        await asyncio.gather(self._reader, return_exceptions=True)


class X11TextInput:
    """Enters text into the focused X11 window."""

    def __init__(self, run: RunCmd, run_input: RunInput, start: StartCmd) -> None:
        self._run = run
        self._run_input = run_input
        self._start = start
        # Pastes borrow the clipboard; overlapping ones would save each other's temporary text as the user's original.
        self._clipboard_lock = asyncio.Lock()

    async def enter(self, text: str, delay_ms: int = 12, chunk_size: int = 50) -> None:
        """Enter `text`; raises RuntimeError when the input tool fails."""
        if text.isascii():
            await self._type_ascii(text, delay_ms, chunk_size)
        else:
            await self._paste(text)

    async def _type_ascii(self, text: str, delay_ms: int, chunk_size: int) -> None:
        """Type in chunks so a long text is not one uninterruptible call; the text goes over stdin, out of the process list."""
        for start in range(0, len(text), chunk_size):
            try:
                await self._run_input(
                    f"xdotool type --delay {delay_ms} --file -", stdin=text[start : start + chunk_size]
                )
            except RuntimeError as exc:
                raise RuntimeError(f"{exc}; typed {start} of {len(text)} characters") from exc

    async def _xclip_write(self, text: str) -> None:
        """Replace the clipboard. xclip forks a selection owner that inherits stdout/stderr, so they are not captured."""
        await self._run_input("xclip -selection clipboard", stdin=text, capture=False)

    async def _restore_clipboard(self, original: str) -> bool:
        """Write the user's clipboard back; False, logged, when that fails.

        An empty or non-text clipboard reads as "" and is still written back, otherwise the pasted text (a credential,
        say) would stay on the clipboard.
        """
        try:
            await self._xclip_write(original)
        except Exception:
            logger.warning("Failed to restore the X11 clipboard after paste", exc_info=True)
            return False
        return True

    async def _own_clipboard(self, text: str) -> _ClipboardOwner:
        """Put `text` on the clipboard through a foreground xclip and return once that xclip owns it."""
        owner = _ClipboardOwner(await self._start(_OWNER_CMD, text))
        try:
            await owner.wait_owned(_OWNER_READY_TIMEOUT_S)
        except BaseException:
            await owner.stop()
            raise
        return owner

    async def _paste(self, text: str) -> None:
        """Paste through the clipboard; the user's original comes back once the application has read the text."""
        async with self._clipboard_lock:
            original, _, _ = await self._run("xclip -selection clipboard -o", timeout=_CLIPBOARD_READ_TIMEOUT_S)
            owner: _ClipboardOwner | None = None
            try:
                owner = await self._own_clipboard(text)
                answered_before = owner.answered
                await self._run_input("xdotool key ctrl+v")
                await asyncio.sleep(_PASTE_SETTLE_S)
                if not await owner.wait_for_read(answered_before, _PASTE_READ_TIMEOUT_S):
                    logger.warning(
                        "No application read the pasted text within %ss; the focused window may ignore Ctrl+V",
                        _PASTE_READ_TIMEOUT_S,
                    )
            finally:
                # Stopping the owner is unconditional: a cancellation during the restore must not leave it serving
                # the pasted text.
                try:
                    restored = await self._restore_clipboard(original)
                    if owner is not None and restored and not await owner.wait_ended(_RESTORE_CONFIRM_TIMEOUT_S):
                        logger.warning(
                            "The restored X11 clipboard was not confirmed within %ss", _RESTORE_CONFIRM_TIMEOUT_S
                        )
                finally:
                    if owner is not None:
                        await owner.stop()
