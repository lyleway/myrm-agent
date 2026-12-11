"""PEP 578 Audit Hook for Sandbox Security.

[INPUT]
- (none)

[OUTPUT]
- install: Install the audit hook.
- get_audit_hook_source_code: function — returns self-contained source string for inlining
- SecurityError: Exception class

[POS]
PEP 578 Audit Hook. Provides C-level interception of dangerous operations (network, fs, process, memory) to prevent LLM code escapes.
"""

import os
import sys


class SecurityError(Exception):
    """Exception raised when a security violation is detected by the PEP 578 Audit Hook."""

    pass


def install(
    workspace_path: str,
    allow_network: bool = False,
    allowed_hosts: frozenset[str] | None = None,
    readonly_workspace: bool = False,
) -> None:
    """Install the audit hook. This function should only be called once per process.

    Args:
        workspace_path: The absolute path to the allowed workspace.
        allow_network: Whether to allow network access. Local AF_UNIX sockets, the channel to the host's tool
            server, are open either way.
        allowed_hosts: Allowed hosts if network is allowed.
        readonly_workspace: Whether the workspace is strictly read-only.
    """
    workspace_real = os.path.realpath(workspace_path)

    # We must allow writes to the system temp directory so standard libraries (like pytest) don't break.
    import tempfile

    tmpdir_real = os.path.realpath(tempfile.gettempdir())

    # Also explicitly allow the workspace's local .tmp if configured and not in readonly mode
    workspace_tmp = os.path.realpath(os.path.join(workspace_real, ".tmp"))

    workspace_roots = (workspace_real, workspace_tmp)
    writable_roots = (workspace_real, tmpdir_real, workspace_tmp)

    def within_any(path: str, roots: tuple[str, ...]) -> bool:
        # Whole-component match: a sibling whose name merely starts with a root's name
        # (``/work`` vs ``/work-evil``) is another directory, not a place inside the root.
        return any(path == root or path.startswith(root.rstrip(os.sep) + os.sep) for root in roots)

    # Disallow ctypes globally to prevent C-level escape.
    # A None entry makes ``import ctypes`` raise ImportError.
    sys.modules["ctypes"] = None  # type: ignore[assignment]
    sys.modules["_ctypes"] = None  # type: ignore[assignment]

    import _socket

    # The tool server is reached over a local AF_UNIX socket, so the socket's own family decides whether an event is
    # network: a connected socket's ``sendmsg`` event carries no address to infer it from. The family is read through
    # the C slot, which a ``socket.socket`` subclass cannot override the way it can the ``family`` property.
    af_unix: int | None = getattr(_socket, "AF_UNIX", None)
    family_slot = _socket.socket.family

    def is_local_socket(sock: object) -> bool:
        try:
            return int(family_slot.__get__(sock)) == af_unix
        except TypeError:  # not a socket object: judged as network
            return False

    def audit_hook(event: str, args: tuple[object, ...]) -> None:
        # 1. Process / Command Execution
        if event in (
            "os.system",
            "os.exec",
            "os.posix_spawn",
            "os.spawn",
            "subprocess.Popen",
        ):
            raise SecurityError(f"Subprocess execution is strictly forbidden in the sandbox. Event: {event}")

        # 2. Memory / C-extension Escape (fallback if ctypes import block is bypassed)
        if event == "ctypes.dlopen":
            raise SecurityError("Dynamic library loading (ctypes) is strictly forbidden.")

        # 3. Network Isolation (TCP connect, UDP send, port bind)
        if event in ("socket.connect", "socket.bind", "socket.sendto", "socket.sendmsg"):
            # CPython raises these as (socket, address); a connected socket's sendmsg has no address (None).
            if args and is_local_socket(args[0]):
                return

            if not allow_network:
                raise SecurityError("Network access is blocked by sandbox policy.")

            # Find the target address tuple regardless of whether args comes from real runtime or mock
            address = None
            for item in reversed(args):
                if isinstance(item, (str, tuple)):
                    address = item
                    break

            if event == "socket.connect" and isinstance(address, tuple) and allowed_hosts is not None:
                host = address[0]
                if host not in allowed_hosts:
                    raise SecurityError(
                        f"Network access to '{host}' is blocked. Allowed hosts: {', '.join(allowed_hosts)}"
                    )

        # 4. File System Isolation
        destructive_events = {
            "os.remove",
            "os.rmdir",
            "os.mkdir",
            "os.chmod",
            "os.chown",
            "os.unlink",
            "os.truncate",
        }
        rename_events = {"os.rename", "os.replace", "os.link", "os.symlink"}

        if event in destructive_events or event in rename_events:
            paths_to_check = [args[0]]
            if event in rename_events and len(args) > 1:
                paths_to_check.append(args[1])

            for p in paths_to_check:
                try:
                    resolved_path = os.path.realpath(str(p))
                except Exception:
                    resolved_path = str(p)

                # mkdir on an already-existing directory is a no-op (or a plain
                # FileExistsError without exist_ok): nothing is created, so there
                # is nothing to protect. Skipping avoids false positives from
                # defensive `makedirs(..., exist_ok=True)` calls on allowed dirs
                # (e.g. TMPDIR), whose audit event fires before the exists check.
                if event == "os.mkdir":
                    try:
                        if os.path.isdir(resolved_path):
                            continue
                    except Exception:
                        pass

                # If readonly_workspace is enabled, writes are blocked in workspace as well
                if readonly_workspace and within_any(resolved_path, workspace_roots):
                    raise SecurityError(
                        f"Destructive file operation ({event}) in workspace blocked by readonly_workspace policy: {resolved_path}"
                    )

                # Destructive operations are ONLY allowed in workspace/temp
                if not within_any(resolved_path, writable_roots):
                    raise SecurityError(
                        f"Destructive file operation ({event}) outside allowed workspace blocked: {resolved_path}"
                    )

        if event == "open":
            path, mode, flags = args
            # We strictly restrict WRITE operations to prevent destruction.
            # mode is a string like 'r', 'w', 'a', '+', 'x'
            # flags is the integer flag (e.g. os.O_RDWR)

            is_write = False
            if isinstance(mode, str):
                is_write = any(m in mode for m in ("w", "a", "+", "x"))
            elif isinstance(flags, int):
                # O_WRONLY = 1, O_RDWR = 2, O_CREAT = 64 (0o100), O_APPEND = 1024 (0o2000)
                is_write = bool(flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND))

            if is_write:
                try:
                    resolved_path = os.path.realpath(str(path))
                except Exception:
                    resolved_path = str(path)

                # If readonly_workspace is enabled, writes inside workspace are blocked
                if readonly_workspace and within_any(resolved_path, workspace_roots):
                    raise SecurityError(
                        f"Write operation inside workspace blocked by readonly_workspace policy: {resolved_path}"
                    )

                # Allow writes to workspace, system temp, and workspace temp
                # Exception for standard pipes
                if not within_any(resolved_path, writable_roots) and resolved_path not in (
                    "/dev/null",
                    "/dev/stdout",
                    "/dev/stderr",
                ):
                    raise SecurityError(f"Write operation outside allowed workspace blocked: {resolved_path}")

            else:
                # Read operation restrictions (prevent reading sensitive system files outside workspace)
                try:
                    resolved_path = os.path.realpath(str(path))
                except Exception:
                    resolved_path = str(path)

                # Credential shield: block reading sensitive developer credentials outside workspace
                if not within_any(resolved_path, (workspace_real,)):
                    sensitive_keywords = [
                        "/.ssh/",
                        "/.aws/",
                        "/.kube/",
                        "/.git-credentials",
                        "/.docker/config.json",
                        "/.netrc",
                        "/etc/shadow",
                        "/etc/passwd",
                    ]
                    if any(kw in resolved_path for kw in sensitive_keywords):
                        raise SecurityError(f"Read access to sensitive file blocked: {resolved_path}")

    sys.addaudithook(audit_hook)


def get_audit_hook_source_code() -> str:
    """Return self-contained PEP 578 audit hook implementation code for inlining in execution wrappers.

    Single Source of Truth (SSOT): Any updates to audit hook policies should be reflected here.
    """
    import inspect

    # Strip the def install line and outer indentation so it can be called or defined directly
    install_source = inspect.getsource(install)
    error_source = inspect.getsource(SecurityError)

    return f"{error_source}\n\n{install_source}\n"
