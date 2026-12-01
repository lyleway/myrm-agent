"""Taint-label extractors for tool arguments (URL, secret file, secret command).

[INPUT]
- core.security.tool_registry.file_args::file_arg_values, strip_read_range (POS: the file-tool path arguments, one definition shared with the engine)
- core.security.tool_registry.url_args::url_arg_values (POS: the URL arguments of the network tools, one definition shared with the engine)

[OUTPUT]
- sanitize_url_for_taint / taint_url_from_args: scheme+host+path only, never credentials, query or fragment; the URLs of one call form one label
- taint_secret_file_from_args: credential-file paths in file-tool arguments (single path or path list)
- taint_secret_command_from_args: credential-file access inside shell command arguments

[POS]
Extractors wired into ``TOOL_SAFETY_METADATA`` as ``taint_extractor`` callbacks, so the
context taint tracker labels where a tool result came from without storing secrets.
"""

from __future__ import annotations

import re

from .file_args import file_arg_values, strip_read_range
from .url_args import url_arg_values


def sanitize_url_for_taint(url: str | None) -> str | None:
    """Sanitize a URL to prevent leaking credentials, sensitive query parameters or hashes.

    Extracts only the scheme, host, and path.
    """
    if not url:
        return None
    try:
        from urllib.parse import urlparse

        parsed = urlparse(url)
        # Reconstruct without credentials (user:pass@), query (?) and fragment (#)
        host = parsed.netloc.rpartition("@")[2]
        return f"{parsed.scheme}://{host}{parsed.path}"
    except Exception:
        # If parsing fails, return a generic string rather than leaking the raw input
        return "invalid_or_redacted_url"


def taint_url_from_args(args: dict[str, object]) -> str | None:
    """The sanitized URLs a call names (a navigation's ``url``, a fetch's ``urls``) as one source label, or None.

    The extractor interface returns one string per call; a fetch names at most five pages, so the label stays short.
    """
    sources = dict.fromkeys(filter(None, map(sanitize_url_for_taint, url_arg_values(args))))
    return ", ".join(sources) or None


_SECRET_FILE_POSITIVE_RE = re.compile(
    r"(?:^|[/\\])(?:\.env(?:\.[a-zA-Z0-9_-]+)?|\.netrc|\.aws[/\\].*|\.ssh[/\\].*|"
    r"id_rsa(?:_[a-zA-Z0-9_-]+)?|id_ed25519|id_ecdsa|id_dsa|"
    r"credentials\.json|token\.txt|master\.key|service[_-]account\.json)(?:$|[?#])",
    re.IGNORECASE,
)

_SECRET_FILE_NEGATIVE_RE = re.compile(
    r"(?:\.example|\.sample|\.template|test_|mock|fixture|spec)",
    re.IGNORECASE,
)

_SECRET_CMD_POSITIVE_RE = re.compile(
    r"(?:\bcat\b|\bhead\b|\btail\b|\bless\b|\bmore\b|\bcp\b|\bmv\b|\bgrep\b|\bcurl\b|\bwget\b|\bpython\b|\bnode\b)"
    r"[\s\S]{1,60}"
    r"(?:~/\.(?:ssh|aws|kube)|\$HOME/\.(?:ssh|aws|kube)|\.env|id_rsa|id_ed25519|credentials\.json|master\.key)",
    re.IGNORECASE,
)


def taint_secret_file_from_args(args: dict[str, object]) -> str | None:
    """Extract the first secret credential path among the tool's file arguments, if any."""
    for raw in file_arg_values(args):
        path_str = strip_read_range(raw)
        # Template markers are judged on the file name: a "spec"/"mock" project folder must not
        # exempt the real .env inside it.
        file_name = re.split(r"[/\\]", path_str)[-1]
        if _SECRET_FILE_POSITIVE_RE.search(path_str) and not _SECRET_FILE_NEGATIVE_RE.search(file_name):
            return f"secret_file:{path_str}"
    return None


def taint_secret_command_from_args(args: dict[str, object]) -> str | None:
    """Extract secret file access from bash / shell command arguments."""
    for key in ("command", "cmd", "script"):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            cmd_str = val.strip()
            if _SECRET_CMD_POSITIVE_RE.search(cmd_str) and not _SECRET_FILE_NEGATIVE_RE.search(cmd_str):
                snippet = cmd_str[:80] + ("..." if len(cmd_str) > 80 else "")
                return f"secret_cmd:{snippet}"
    return None
