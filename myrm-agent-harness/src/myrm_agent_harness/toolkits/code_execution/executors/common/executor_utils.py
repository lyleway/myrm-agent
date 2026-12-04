"""Common utility functions for code executors.

Provides artifact filtering, output truncation, and error extraction.

[INPUT]
- core.security.redact::close_open_key (POS: Ends a private key that a cut leaves open in the kept head)
- utils.text_utils::smart_truncate (POS: Head+tail truncation)

[OUTPUT]
- should_ignore_artifact: Check if a file name is one of the sandbox's own files, which artifact collection skips: a pattern names
  a whole file, or a suffix when it starts with ``*``; a user file that only contains such a name is kept.
- should_filter_skill_resource: Check if a file is a skill resource that should be filtered from artifacts.
- truncate_output: Truncate oversized output, preserving head and tail; a private key the cut goes through is closed in the head.
- extract_short_error: Extract key error information from a traceback.

[POS]
Common utility functions for code executors.
"""

from pathlib import Path

from myrm_agent_harness.core.security.redact import close_open_key
from myrm_agent_harness.utils.text_utils import smart_truncate

# File patterns to ignore during artifact collection (temp/system files)
IGNORED_ARTIFACT_PATTERNS = [
    "_metadata.json",
    ".DS_Store",
    "__pycache__",
    "*.pyc",
    ".git",
    ".gitignore",
    "run.py",
    "user_code.py",
]


def should_ignore_artifact(filename: str) -> bool:
    """Check if a file should be ignored during artifact collection.

    A pattern names a whole file, or a file suffix when it starts with ``*``. A file that only contains a
    pattern (``autorun.py``, ``video_metadata.json``) is the user's output and is kept, which is the rule the
    artifact processor behind the scanner applies to the same names.

    Args:
        filename: Filename (without path).

    Returns:
        True if the file should be ignored.
    """
    for pattern in IGNORED_ARTIFACT_PATTERNS:
        if pattern.startswith("*"):
            if filename.endswith(pattern[1:]):
                return True
        elif filename == pattern:
            return True
    return False


def should_filter_skill_resource(relative_path: str | Path) -> bool:
    """Check if a file is a skill resource that should be filtered from artifacts.

    Files under ``.claude/skills/`` are treated as system resources (like
    node_modules or .venv), not user-generated output. Skill output should
    be placed in the workspace root or an output/ directory.

    Args:
        relative_path: Path relative to workspace root.

    Returns:
        True if the file is a skill resource.

    Examples:
        >>> should_filter_skill_resource(".claude/skills/ui-ux-pro-max/data/colors.csv")
        True
        >>> should_filter_skill_resource("output.html")
        False
    """
    path_parts = Path(relative_path).parts
    return len(path_parts) >= 2 and path_parts[0] == ".claude" and path_parts[1] == "skills"


# ============================================================
# Output size limits
# ============================================================

# Max output chars (prevents OOM and oversized LLM context)
MAX_OUTPUT_CHARS = 200_000


def truncate_output(text: str, max_chars: int = MAX_OUTPUT_CHARS) -> str:
    """Truncate oversized output, preserving head and tail.

    Execution output is tail-heavy (latest output is most relevant),
    so we use 70% tail budget by default. When the tail contains
    error diagnostics, smart_truncate further increases the tail share.

    The output is scrubbed after the cut, and a private key whose end marker the cut dropped would take the notice and
    the tail with it, so the head closes that key (``close_open_key``), which can lengthen the head by a few dozen
    characters.
    """
    return smart_truncate(text, max_chars, tail_ratio=0.7, close_head=close_open_key)


def extract_short_error(error: str | None) -> str | None:
    """Extract key error information from a traceback.

    Strategy:
    1. MCPError: preserve full content from MCPError onwards
    2. Find last exception line (ErrorType: message)
    3. Fallback: last non-empty line
    4. Limit to 1000 characters

    Args:
        error: Full traceback string.

    Returns:
        Short error message, or None if input is empty.
    """
    if not error:
        return None

    if "MCPError:" in error:
        start = error.find("MCPError:")
        return error[start : start + 1000]

    lines = [line.strip() for line in error.strip().split("\n") if line.strip()]
    if not lines:
        return error[:1000]

    for line in reversed(lines):
        if ": " in line and not line.startswith("File ") and not line.startswith("in "):
            return line[:1000]

    return lines[-1][:1000]
