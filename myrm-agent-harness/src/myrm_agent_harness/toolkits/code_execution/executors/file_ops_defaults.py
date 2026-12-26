"""Default file operations of a code executor, each run as a shell command through ``execute_bash``.

An executor that does a file operation natively (``LocalExecutor`` with pathlib) overrides the method; any other
executor gets the shell version here, so the operations work wherever a bash command runs.

[INPUT]
- toolkits.code_execution.executors.granted_roots::granted_root_containing, refuse_write_into_readonly_grant (POS: the directories the user granted widen the workspace boundary; read-only ones refuse writes)
- toolkits.code_execution.executors.gunzip::gunzip_bounded (POS: bounded gzip decompression)
- toolkits.code_execution.executors.models::ExecutionContext, ExecutionResult (POS: execution data types)
- toolkits.code_execution.executors.shell_file_transfer::read_bytes_via_shell, write_bytes_via_shell (POS: chunked byte-exact file transfer over a shell)

[OUTPUT]
- FileOpsDefaults: mixin of the default file operations; ``CodeExecutor`` inherits it.

[POS]
Shell-built defaults of the file operations; the executor's interface and lifecycle are in base.py.
"""

import logging
import shlex
import uuid
from pathlib import Path
from typing import TYPE_CHECKING

from myrm_agent_harness.toolkits.code_execution.executors.granted_roots import (
    granted_root_containing,
    refuse_write_into_readonly_grant,
)
from myrm_agent_harness.toolkits.code_execution.executors.gunzip import gunzip_bounded
from myrm_agent_harness.toolkits.code_execution.executors.models import ExecutionContext, ExecutionResult
from myrm_agent_harness.toolkits.code_execution.executors.shell_file_transfer import (
    read_bytes_via_shell,
    write_bytes_via_shell,
)

logger = logging.getLogger(__name__)


class FileOpsDefaults:
    """Default file operations built on ``execute_bash``; a subclass overrides the ones it does natively."""

    if TYPE_CHECKING:
        # Provided by CodeExecutor.
        @property
        def workspace_path(self) -> str: ...

        async def execute_bash(self, context: ExecutionContext) -> ExecutionResult: ...

    def _log_context_file_access(self, resolved_path: str, success: bool = True) -> None:
        """Log context file access for offload mechanism validation."""
        if resolved_path.startswith(".context/") or "/.context/" in resolved_path:
            if success:
                logger.info(
                    "CONTEXT_ACCESS path=%s method=read_file success=true",
                    resolved_path,
                )
            else:
                logger.warning(
                    "CONTEXT_ACCESS path=%s method=read_file success=false",
                    resolved_path,
                )

    async def read_file(self, path: str) -> str:
        """Read a file from the execution environment.

        Automatically decompresses gzip files (.gz extension).
        Subclasses can override for native I/O performance.
        """
        safe = await self.resolve_path(path)
        self._log_context_file_access(safe, success=True)
        try:
            data = await read_bytes_via_shell(self._exec_bash, safe, path)
        except OSError:
            self._log_context_file_access(safe, success=False)
            raise
        if safe.endswith(".gz"):
            data = gunzip_bounded(data)
        return data.decode("utf-8")

    async def read_file_bytes(self, path: str) -> bytes:
        """Read a file as bytes."""
        safe = await self.resolve_path(path)
        return await read_bytes_via_shell(self._exec_bash, safe, path)

    async def write_file(self, path: str, content: str) -> None:
        """Write text content to a file."""
        await self.write_file_bytes(path, content.encode())

    async def write_file_bytes(self, path: str, content: bytes) -> None:
        """Write binary content to a file."""
        safe = await self._resolve_for_write(path)
        await write_bytes_via_shell(self._exec_bash, safe, path, content)

    async def write_file_atomic(self, path: str, content: str) -> None:
        """Atomically replace a text file through a same-directory temporary file."""
        await self._write_file_atomic(path, content)

    async def write_file_bytes_atomic(self, path: str, content: bytes) -> None:
        """Atomically replace a binary file through a same-directory temporary file."""
        await self._write_file_atomic(path, content)

    async def _write_file_atomic(self, path: str, content: str | bytes) -> None:
        target = await self.resolve_path(path)
        target_path = Path(target)
        tmp_name = f".atomic_{uuid.uuid4().hex}_{target_path.name}"
        tmp_relative = str(Path(path).parent / tmp_name)
        if tmp_relative.startswith("./"):
            tmp_relative = tmp_relative[2:]

        if isinstance(content, bytes):
            await self.write_file_bytes(tmp_relative, content)
        else:
            await self.write_file(tmp_relative, content)

        tmp_path = await self.resolve_path(tmp_relative)
        result = await self._exec_bash(
            f"mkdir -p {shlex.quote(str(target_path.parent))} && mv -f {shlex.quote(tmp_path)} {shlex.quote(target)}"
        )
        if not result.success:
            await self._exec_bash(f"rm -f {shlex.quote(tmp_path)}")
            raise OSError(f"Atomic replace failed for '{path}': {result.error or result.stderr}")

    async def delete_file(self, path: str) -> None:
        """Delete a file."""
        safe = await self._resolve_for_write(path)
        await self._exec_bash(f"rm -f {shlex.quote(safe)}")

    async def file_exists(self, path: str) -> bool:
        """Check if a file or directory exists."""
        safe = await self.resolve_path(path)
        result = await self._exec_bash(f"test -e {shlex.quote(safe)} && echo 1 || echo 0")
        return result.stdout.strip() == "1"

    async def is_dir(self, path: str) -> bool:
        safe = await self.resolve_path(path)
        result = await self._exec_bash(f"test -d {shlex.quote(safe)} && echo 1 || echo 0")
        return result.stdout.strip() == "1"

    async def file_size(self, path: str) -> int:
        """Size in bytes of a regular file, measured without reading its content.

        Raises FileNotFoundError when the path does not exist and OSError when it is not a regular file
        (directory, FIFO, device, socket): opening those can block forever or never end.
        """
        safe = await self.resolve_path(path)
        quoted = shlex.quote(safe)
        result = await self._exec_bash(
            f"if [ -f {quoted} ]; then wc -c < {quoted}; elif [ -e {quoted} ]; then echo NOT_REGULAR; else echo MISSING; fi"
        )
        answer = result.stdout.strip()
        if answer == "MISSING":
            raise FileNotFoundError(f"File not found: {path}")
        if not answer.isdigit():
            raise OSError(f"Not a regular file: {path}")
        return int(answer)

    async def list_files(self, path: str = ".", pattern: str = "*") -> list[str]:
        """List files matching a pattern."""
        safe = await self.resolve_path(path)
        result = await self._exec_bash(f"find {shlex.quote(safe)} -maxdepth 1 -name {shlex.quote(pattern)} -type f")
        return [line for line in result.stdout.strip().splitlines() if line] if result.success else []

    async def resolve_path(self, relative_path: str) -> str:
        """Resolve a relative path to absolute, with path traversal detection.

        A network share or NT-namespace spelling is refused before anything resolves it: on Windows, resolving
        such a path connects to the host it names. A leading ``~`` is the user's home, the file the permission
        engine judged, not a directory called ``~`` in the workspace, so it meets the boundary like any absolute path.
        The container alias ``/workspace`` is the workspace: ``core.security.path.opened_path`` reads it the same way,
        so the engine judges the file this opens.
        """
        from myrm_agent_harness.core.security.path import (
            container_relative,
            expand_home,
            is_network_or_nt_path,
            is_within_boundary,
            network_path_refusal,
        )

        if is_network_or_nt_path(relative_path):
            raise ValueError(network_path_refusal(relative_path))

        wp = Path(self.workspace_path).resolve()

        clean = expand_home(container_relative(relative_path) or relative_path)

        if Path(clean).is_absolute():
            resolved = Path(clean).resolve()
        else:
            resolved = (wp / clean).resolve()

        if not is_within_boundary(resolved, wp) and granted_root_containing(resolved) is None:
            raise ValueError(f"Path traversal detected: {relative_path} (workspace is {wp})")
        return str(resolved)

    async def _resolve_for_write(self, path: str) -> str:
        """``resolve_path`` for a mutation: a directory the user granted read-only refuses it."""
        safe = await self.resolve_path(path)
        refuse_write_into_readonly_grant(safe, self.workspace_path)
        return safe

    async def _exec_bash(self, command: str) -> ExecutionResult:
        """Internal bash execution helper for default file operations."""
        ctx = ExecutionContext(code=command, work_dir=self.workspace_path)
        return await self.execute_bash(ctx)
