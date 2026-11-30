"""拦截破坏性命令（重置、递归删除、清理等）。

规则表对 `command_readings` 给出的每一种读法各判一遍：原文；原文交给 shell 的每段脚本（任意写法的 `sh -c`、
`eval`、`trap` 处理器、`$(…)` 与反引号）；以及这些文本里的每条命令单独成文。包一层 shell 不改变实际运行的命令，
所以包裹写法不能让它逃过；读不全的命令行不凭已读部分放行，直接拒绝。

[INPUT]
- toolkits.code_execution.security.shell_command_readings::UNREAD_EVIDENCE, command_readings (POS: The texts the shell command rule tables are matched against, bounded)

[POS]
bash 预检子包的一部分；由 __init__.py 聚合导出。
"""

from __future__ import annotations

import logging
import re
from typing import Final

from myrm_agent_harness.core.security.redact import command_preview
from myrm_agent_harness.toolkits.code_execution.security.shell_command_readings import UNREAD_EVIDENCE, command_readings

logger = logging.getLogger(__name__)

# The category of a command line the readings could not hold in full.
_UNREADABLE_CATEGORY: Final = "UNREADABLE"


# ---------------------------------------------------------------------------
# Destructive Command Preflight
# ---------------------------------------------------------------------------

_DESTRUCTIVE_COMMAND_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"\bgit\s+reset\s+--(?:hard|merge)\b", re.IGNORECASE),
        "git reset --hard / --merge",
    ),
    (
        re.compile(
            r"\bgit\s+checkout\s+(?:-[a-zA-Z]+\s+|--force\s+)*(?:--\s+)?\.(?:[\s;&|]|$)",
            re.IGNORECASE,
        ),
        "git checkout .",
    ),
    (
        re.compile(
            r"\bgit\s+restore\s+(?:[^\n;&|]*\s+)?(?:\.|\*)(?:[\s;&|]|$)",
            re.IGNORECASE,
        ),
        "git restore . / *",
    ),
    (
        re.compile(r"\bgit\s+clean\s+-[a-zA-Z]*[fdx]", re.IGNORECASE),
        "git clean -fd / -xdf",
    ),
    (
        re.compile(
            r"\brm\s+-[a-zA-Z]*[rf][a-zA-Z]*\s+(?:\*|\.|\/|\.\/)(?:[\s;&|]|$)",
            re.IGNORECASE,
        ),
        "rm -rf * / . / /",
    ),
)


def _strip_quotes_for_destructive_check(text: str) -> str:
    """Strip quoted literals so harmless mentions in echo/grep pass without false alarms."""
    cleaned = re.sub(r"\\.", " ", text)
    cleaned = re.sub(r"'[^']*'", "''", cleaned)
    cleaned = re.sub(r'"[^"]*"', '""', cleaned)
    return cleaned


def _detect_destructive_tokens(segment: str) -> str | None:
    """Token-based semantic detection to catch flag permutations and argument displacement."""
    tokens = segment.strip().split()
    if not tokens:
        return None

    # Git command inspection
    if "git" in tokens:
        git_idx = tokens.index("git")
        args = tokens[git_idx + 1 :]
        if args:
            subcmd_idx = 0
            while subcmd_idx < len(args) and args[subcmd_idx].startswith("-"):
                if args[subcmd_idx] in ("-C", "-c", "--git-dir", "--work-tree") and subcmd_idx + 1 < len(args):
                    subcmd_idx += 2
                else:
                    subcmd_idx += 1

            if subcmd_idx < len(args):
                subcmd = args[subcmd_idx]
                sub_args = args[subcmd_idx + 1 :]

                if subcmd == "reset":
                    for arg in sub_args:
                        if arg in ("--hard", "--merge"):
                            return f"git reset {arg}"

                elif subcmd == "checkout":
                    target_tokens = set(sub_args)
                    if "." in target_tokens and "-b" not in sub_args and "-B" not in sub_args:
                        return "git checkout ."

                elif subcmd == "restore":
                    target_tokens = set(sub_args)
                    if "." in target_tokens or "*" in target_tokens:
                        return "git restore ."

                elif subcmd == "clean":
                    flags: set[str] = set()
                    for arg in sub_args:
                        if arg.startswith("-") and not arg.startswith("--"):
                            flags.update(arg[1:])
                        elif arg in ("--force", "-f"):
                            flags.add("f")
                    if "f" in flags and ("d" in flags or "x" in flags):
                        return "git clean -fd"

    # rm command inspection
    if "rm" in tokens:
        rm_idx = tokens.index("rm")
        if (
            rm_idx == 0
            or tokens[rm_idx - 1] in ("sudo", "env", "xargs", "do", "then")
            or any(t == "xargs" for t in tokens[:rm_idx])
        ):
            rm_args = tokens[rm_idx + 1 :]
            rm_flags: set[str] = set()
            targets: list[str] = []
            for arg in rm_args:
                if arg == "--":
                    continue
                if arg.startswith("-") and not arg.startswith("--"):
                    rm_flags.update(arg[1:])
                elif arg in ("--recursive", "-r", "-R"):
                    rm_flags.add("r")
                elif arg in ("--force", "-f"):
                    rm_flags.add("f")
                else:
                    targets.append(arg)

            if "r" in rm_flags and "f" in rm_flags:
                for t in targets:
                    if t in ("*", ".", "/", "./", "./*", ".*"):
                        return f"rm -rf {t}"

    return None


def _destructive_label(text: str) -> str | None:
    """The label of the destructive command *text* holds, or None."""
    sanitized = _strip_quotes_for_destructive_check(text)

    # 1. Fast regex scan
    for pattern, pattern_label in _DESTRUCTIVE_COMMAND_PATTERNS:
        if pattern.search(sanitized):
            return pattern_label

    # 2. Token-based semantic scan for displaced flags and permutations
    for segment in re.split(r"[;&|\n]+", sanitized):
        if detected := _detect_destructive_tokens(segment):
            return detected
    return None


def evaluate_high_impact_command(command: str) -> tuple[bool, str | None, str]:
    """Evaluate whether a shell command constitutes a high-impact irreversible workspace operation.

    The command is judged in every reading ``command_readings`` gives, so a destructive command is found wherever the
    shell would run it: in the line, in a script the line hands to a shell (``bash -lc '...'``, ``eval``, ``trap``,
    ``$(...)``), or after a quote that throws the line's own masking off. A command line the readings cannot hold in
    full is reported as high-impact in category ``UNREADABLE``: the part left unread may hold the command.

    Returns:
        tuple of (is_high_impact, pattern_label, risk_category)
    """
    readings = command_readings(command)
    for text in readings.texts:
        if label := _destructive_label(text):
            category = "WORKSPACE_PURGE" if "rm -rf" in label else "UNCOMMITTED_RESET"
            return True, label, category

    if not readings.complete:
        return True, UNREAD_EVIDENCE, _UNREADABLE_CATEGORY
    return False, None, "SAFE"


def check_destructive_commands(command: str) -> None:
    """Block destructive commands that irreversibly wipe workspace state.

    Raises:
        ToolError: If destructive workspace command is detected, or the command is too large or too deeply
            nested to be checked.
    """
    from myrm_agent_harness.utils.errors import ToolError

    is_high_impact, detected_label, category = evaluate_high_impact_command(command)
    if category == _UNREADABLE_CATEGORY:
        logger.warning("Unreadable command refused: %s", command_preview(command, 100))
        raise ToolError(
            "Command blocked (security): it is too large or too deeply nested to check for destructive commands.",
            user_hint="Split it into smaller commands.",
        )
    if is_high_impact and detected_label:
        logger.warning(
            "Destructive workspace command blocked (%s): %s in %s",
            category,
            detected_label,
            command_preview(command, 100),
        )
        raise ToolError(
            f"Command blocked (destructive workspace command): Detected '{detected_label}' in command '{command.strip()}'. "
            "Destructive commands that permanently discard uncommitted changes or wipe workspace files are prohibited. "
            "If the user explicitly requested resetting the workspace, please ask the user for confirmation.",
            user_hint=(
                f"Destructive command '{detected_label}' is prohibited to protect uncommitted changes. "
                "Inspect errors and resolve issues without wiping the workspace. "
                "If you need to discard changes in a specific file, use git checkout -- <file> or target the specific file."
            ),
            diagnostic_info={
                "destructive_command_prohibited": True,
                "command_label": detected_label,
                "risk_category": category,
            },
        )
