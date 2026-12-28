"""Shell command rule tables — the pattern catalogue behind the analyzer layers.

Pure data: literal and regex rules grouped by analyzer layer. Detection logic,
quote-aware preprocessing and threat classification live in
``shell_command_analyzer``; keeping the catalogue separate lets rules be added
without growing the engine module.

Layers served:
- Layer 1 (raw string): ``BINARY_INJECTION`` (CR/NUL) and ``INVISIBLE_UNICODE``.
- Layer 1.5 (raw string): ``ANSI_C_QUOTE_RE`` / ``LOCALE_QUOTE_RE`` quoting evasion.
- Layer 2 (quote-stripped, BLOCK): ``INJECTION_VECTORS_COMPILED`` (shell syntax) and
  ``DANGEROUS_COMMANDS_COMPILED``.
- Layer 3 (quote-stripped, ESCALATE): ``SUSPICIOUS_PATTERNS_COMPILED``.

[INPUT]
- None (stdlib only; no dependency on analyzer types)

[OUTPUT]
- BINARY_INJECTION / INVISIBLE_UNICODE: (literal, description) pairs checked on the raw string.
- ANSI_C_QUOTE_RE / LOCALE_QUOTE_RE: compiled quoting-evasion detectors.
- INJECTION_VECTORS_COMPILED: syntax-injection vectors (``$()``, backtick, ``${}``, process substitution).
- DANGEROUS_COMMANDS_COMPILED: BLOCK-level dangerous command patterns (case-insensitive).
- PYTHON_INLINE_EXECUTION: The refusal text of a ``python -c`` that is not the whole command, the one rule of layer 2 read from words and not matched as text.
- PYTHON_INLINE_IN_BACKGROUND: The refusal text of a ``python -c`` in a background job, which runs no Python wrapper.
- SUSPICIOUS_PATTERNS_COMPILED: ESCALATE-level suspicious patterns (case-insensitive).

[POS]
Data tier of the shell command analyzer; consumed only by ``shell_command_analyzer``.
"""

from __future__ import annotations

import re
from typing import Final

# ---------------------------------------------------------------------------
# Layer 1: BLOCK — binary injection & Unicode obfuscation (raw string)
# ---------------------------------------------------------------------------

BINARY_INJECTION: tuple[tuple[str, str], ...] = (
    ("\r", "embedded carriage return"),
    ("\x00", "null byte"),
)

INVISIBLE_UNICODE: tuple[tuple[str, str], ...] = (
    ("\u200b", "zero-width space"),
    ("\u200c", "zero-width non-joiner"),
    ("\u200d", "zero-width joiner"),
    ("\u2060", "word joiner"),
    ("\ufeff", "zero-width no-break space (BOM)"),
    ("\u200e", "left-to-right mark"),
    ("\u200f", "right-to-left mark"),
    ("\u202a", "left-to-right embedding"),
    ("\u202b", "right-to-left embedding"),
    ("\u202c", "pop directional formatting"),
    ("\u202d", "left-to-right override"),
    ("\u202e", "right-to-left override"),
)

# ---------------------------------------------------------------------------
# Layer 1.5: BLOCK — ANSI-C / locale quoting evasion (raw string)
# ---------------------------------------------------------------------------
# ANSI-C quoting ($'...') allows \xHH, \NNN, \uHHHH escape sequences that
# decode at shell level, completely bypassing regex-based command detection.
# Locale quoting ($"...") allows similar evasion. Both are never produced by
# legitimate LLM code generation and always indicate obfuscation attempts.

ANSI_C_QUOTE_RE = re.compile(r"\$'[^']*'")
LOCALE_QUOTE_RE = re.compile(r'\$"[^"]*"')

# ---------------------------------------------------------------------------
# Layer 2: BLOCK — injection vectors & dangerous commands (quote-stripped)
# ---------------------------------------------------------------------------

# Category ``injection`` is reserved for these shell-syntax vectors: a style policy
# for LLM-generated one-liners that callers vetting human-authored commands (the
# hook gate) may waive. Control-character smuggling (``BINARY_INJECTION``) is
# categorised ``binary_injection`` so such a waiver can never cover it.
_INJECTION_VECTORS: tuple[tuple[str, str], ...] = (
    (r"\$\(", "$() command substitution"),
    (r"`", "backtick command substitution"),
    (r"\$\{", "${} variable expansion"),
    (r"<\(", "process substitution <()"),
    (r">\(", "process substitution >()"),
)

INJECTION_VECTORS_COMPILED: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern), desc) for pattern, desc in _INJECTION_VECTORS
)

# An ``rm`` operand ends at white space, at the end of the command, or at a character that ends it with no space
# between (``rm -fr / >log``, ``rm -rf ~;ls``, the ``)`` of ``(rm -rf ~)``), so ``rm -fr / # note`` and
# ``find . -exec rm -rf / \;`` end it as ``rm -rf /`` does.
_OPERAND_END = r"(?=\s|$|[;&|<>)])"
_ROOT_OPERAND = rf"/{_OPERAND_END}"
# The whole home (``~``, ``$HOME``) with its top level (``/``, ``/*``, ``/**``). A path below it is the path layer's to
# judge against the session workspace, so ``rm -rf ~/projects/app/build`` is not refused by a rule of this table.
_HOME_VARIABLE = r"\$\{?HOME\}?"
_HOME_OPERAND = rf"(?:~|{_HOME_VARIABLE})(?:/+(?:\*+/*)?)?{_OPERAND_END}"

_DANGEROUS_COMMANDS: tuple[tuple[str, str], ...] = (
    (rf"\brm\s+(-[a-zA-Z]*[rf][a-zA-Z]*\s+)*{_ROOT_OPERAND}", "Deleting root directory"),
    (r"\brm\s+(-[a-zA-Z]*[rf][a-zA-Z]*\s+)*/\*", "Deleting all files in root"),
    (rf"\brm\s+(-[a-zA-Z]*[rf][a-zA-Z]*\s+)*{_HOME_OPERAND}", "Deleting home directory"),
    (r"\brm\s+-rf\s+/(?!\w)", "Recursive force delete from root"),
    # Long-form options: --force, --recursive, --no-preserve-root
    (r"\brm\s+(\S+\s+)*--no-preserve-root\b", "Bypassing rm safety with --no-preserve-root"),
    (rf"\brm\s+(\S+\s+)*(--force|--recursive)\s+(\S+\s+)*{_ROOT_OPERAND}", "Deleting root (long-form options)"),
    (r"\brm\s+(\S+\s+)*(--force|--recursive)\s+(\S+\s+)*/\*", "Deleting root files (long-form options)"),
    (rf"\brm\s+(\S+\s+)*(--force|--recursive)\s+(\S+\s+)*{_HOME_OPERAND}", "Deleting home (long-form options)"),
    # Options-after-operand: rm /path -rf, rm ~ -rf
    (r"\brm\s+/\s+-[a-zA-Z]*[rf][a-zA-Z]*", "Deleting root (options after path)"),
    (r"\brm\s+/\*\s+-[a-zA-Z]*[rf][a-zA-Z]*", "Deleting root files (options after path)"),
    (rf"\brm\s+{_HOME_OPERAND}\s+-[a-zA-Z]*[rf][a-zA-Z]*", "Deleting home (options after path)"),
    (r"\bmkfs\.\w+", "Formatting filesystem"),
    (r"\bdd\s+.*\bof=/dev/", "Direct disk write"),
    (r">\s*/dev/sd[a-z]", "Overwriting disk device"),
    (r"\bshred\s+", "Secure file deletion"),
    (r":\(\)\s*\{[^}]*\}\s*;?\s*:", "Fork bomb"),
    (r"\bwhile\s+true\s*;\s*do\s+fork", "Fork loop"),
    (r"\bsudo\s+", "Privilege escalation via sudo"),
    (r"\bsu\s+(-|\w)", "Switch user"),
    (r"\bchmod\s+[0-7]*777\b", "Setting world-writable permissions"),
    (r"\bchmod\s+(-[a-zA-Z]*\s+)?0{1,4}\b", "Stripping all permissions (chmod 0)"),
    (r"\bchown\s+root", "Changing ownership to root"),
    (r"\bsystemctl\s+(stop|disable|mask)\s+", "Stopping system services"),
    (r"\bservice\s+\w+\s+(stop|disable)", "Stopping services"),
    (r"\binit\s+[0156]", "Changing runlevel"),
    (r"\bshutdown\b", "System shutdown"),
    (r"\breboot\b", "System reboot"),
    (r"\bhalt\b", "System halt"),
    (r"\bpoweroff\b", "System poweroff"),
    (r"\bnmap\s+", "Network scanning"),
    (r"\bnetcat\s+.*-e\s+", "Netcat reverse shell"),
    (r"\bnc\s+.*-e\s+", "Netcat reverse shell"),
    # A named pipe feeds a shell whose output goes out over netcat, in whatever order the three appear. Anchored at
    # the start, the lookaheads scan the command once; the match then spans it, so the reason shows the whole command.
    (
        r"\A(?=.*\bmkfifo\b)(?=.*\b(?:nc|ncat|netcat)\b)(?=.*\|\s*(?:\S*/)?(?:sh|bash|zsh)\b).*",
        "Named-pipe reverse shell",
    ),
    (r"\bfind\s+/\s.*-delete\b", "Deleting files from root directory"),
    (rf"\bfind\s+{_HOME_OPERAND}.*-delete\b", "Deleting files from home directory"),
    (r"\bcat\s+/etc/(passwd|shadow)", "Reading sensitive system files"),
    (r">\s*/etc/", "Overwriting system config files"),
    (r"\bhistory\s+-c\b", "Clearing command history"),
    (r"\brm\s+.*\.bash_history", "Deleting bash history"),
    (r">\s*/var/log/", "Clearing system logs"),
    (r"\binsmod\b", "Loading kernel module"),
    (r"\brmmod\b", "Removing kernel module"),
    (r"\bmodprobe\b", "Kernel module operation"),
    (r"\bmount\s+", "Mounting filesystems"),
    (r"\bumount\s+", "Unmounting filesystems"),
    (r"\bchroot\b", "Changing root directory"),
    (r"\bexport\s+PATH=.*:", "PATH manipulation"),
    # --- encoded execution (piping decoded content to shell) ---
    (r"\becho\s+\S+\s*\|\s*base64\s+-d\s*\|\s*(ba)?sh\b", "Base64-encoded shell execution"),
    (r"\bprintf\s+.*\|\s*(ba)?sh\b", "Printf-piped shell execution"),
    (r"\bxxd\s+-r\s*\|\s*(ba)?sh\b", "Hex-decoded shell execution"),
    # --- interpreter inline execution (``python -c`` is read from words, see ``PYTHON_INLINE_EXECUTION``) ---
    (r"\bnode\s+(-e|--eval)\s+", "Node.js inline execution"),
    (r"\bperl\s+-e\s+", "Perl inline execution"),
    (r"\bruby\s+-e\s+", "Ruby inline execution"),
    (r"\bphp\s+-r\s+", "PHP inline execution"),
    (r"\blua\s+-e\s+", "Lua inline execution"),
    (r"\bawk\s+'BEGIN\s*\{", "AWK inline program execution"),
    (r"\bbun\s+(-e|--eval)\s+", "Bun inline execution"),
    (r"\bdeno\s+eval\s+", "Deno inline execution"),
    (r"\bosascript\s+(\S+\s+)*?-e\s+", "AppleScript inline execution"),
    # ``-e``, ``-enc`` and ``-encodedcommand`` pass the script base64-encoded, which no text rule of this table reads.
    (r"\b(pwsh|powershell)\s+(\S+\s+)*?-(command|c|encodedcommand|enc|e)\s", "PowerShell inline execution"),
    # --- SQL destructive commands (often piped to sqlite3 or psql) ---
    (r"\bDROP\s+(TABLE|DATABASE)\b", "SQL DROP"),
    (r"\bDELETE\s+FROM\b(?!.*\bWHERE\b)", "SQL DELETE without WHERE"),
    (r"\bTRUNCATE\s+(TABLE)?\s*\w", "SQL TRUNCATE"),
    # --- system binary / shell config overwrite ---
    (r">\s*(/usr/bin/|/bin/|/sbin/)\w", "Overwriting system binaries"),
    (r">\s*~/?\.(bashrc|profile|zshrc|bash_profile|zprofile)", "Overwriting shell startup files"),
    # --- SSH access persistence (key planting / client config hijack) ---
    (r"(?:>|\btee\b)[^|;&]*\.ssh/(?:authorized_keys2?|config)\b", "Modifying SSH access files"),
    # --- process environment leakage ---
    (r"/proc/[^/]+/environ\b", "Reading process environment variables"),
    # --- bash built-in networking (bypasses firewall / tool allowlists) ---
    (r"/dev/tcp/", "Bash built-in networking (bypass)"),
    # --- configuration protection ---
    (
        r"(?:>|sed\s|awk\s|rm\s|cp\s|mv\s).*?(?:\s|^|/)(eslint\.config\.[a-z]+|\.eslintrc(\.[a-z]+)?|\.prettierrc(\.[a-z]+)?|prettier\.config\.[a-z]+|biome\.jsonc?|\.?ruff\.toml|tsconfig(\..+)?\.json|\.stylelintrc(\.[a-z]+)?|\.markdownlint(rc|\.[a-z]+)|\.shellcheckrc|jest\.config\.[a-z]+|commitlint\.config\.[a-z]+|\.cursorrules|rule\.mdc)(?:\s|$)",
        "Modifying configuration file via shell",
    ),
    # --- lockfile protection (allows rm/mv for resetting, blocks sed/awk/echo for text manipulation) ---
    (
        r"(?:>|sed\s|awk\s|echo\s).*?(?:\s|^|/)(package-lock\.json|uv\.lock|poetry\.lock|pnpm-lock\.yaml|bun\.lockb|yarn\.lock|go\.sum|Cargo\.lock|Gemfile\.lock|composer\.lock)(?:\s|$)",
        "Modifying lockfile via shell",
    ),
)

DANGEROUS_COMMANDS_COMPILED: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern, re.IGNORECASE), desc) for pattern, desc in _DANGEROUS_COMMANDS
)

# The refusal of a ``python -c`` that is not the whole command. A ``python -c`` that is runs in the Python wrapper and
# never reaches the analyzer; any other (behind a pipe, a wrapper, an interpreter path or option, other commands) is a
# shell command, refused with the way to run it. It is no pattern of the tables above: ``inline_python`` reads the
# words of each command line, so a run is found behind options and a version and a sentence that names it is not.
PYTHON_INLINE_EXECUTION: Final = (
    "Python inline execution: send `python -c` alone as the whole command, "
    "or use a heredoc (`python3 - <<'PY'`) or a script file"
)

# The refusal of a ``python -c`` in a background job, which runs no Python wrapper, so even a lone one is refused there.
# The route it names is a script file the job starts; the foreground's "send it alone" would be refused again.
PYTHON_INLINE_IN_BACKGROUND: Final = (
    "Python inline execution: a background job has no Python wrapper, so `python -c` is refused in it; "
    "put the program in a script file and start that file"
)


# ---------------------------------------------------------------------------
# Layer 3: ESCALATE — suspicious but potentially legitimate (quote-stripped)
# ---------------------------------------------------------------------------

_SUSPICIOUS_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\bcurl\s+.*\|\s*(ba)?sh\b", "Remote code execution via curl | sh"),
    (r"\bwget\s+.*\|\s*(ba)?sh\b", "Remote code execution via wget | sh"),
    (r"\bcurl\s+.*\|\s*python", "Remote code execution via curl | python"),
    (r"\bwget\s+.*\|\s*python", "Remote code execution via wget | python"),
    (r"\beval\s+", "Dynamic code execution via eval"),
    (r"\bbase64\s+-d", "Base64 decode (potential encoding bypass)"),
    # --- scheduled-task persistence: install/edit/remove (``crontab -l`` listing stays clean) ---
    (r"\bcrontab\s+(?:-[eri]\b|-(?:\s|$)|[^-\s])", "Cron table modification (persistence)"),
    # --- heredoc execution ---
    (r"<<\s*\w+\s*\n.*\b(ba)?sh\b", "Heredoc shell execution"),
    # --- hex escape in non-ANSI-C context (e.g. printf/echo -e) ---
    (r"\\x[0-9a-fA-F]{2}", "Hex escape sequence (potential obfuscation)"),
    # --- network listening / tunneling tools (dangerous in sandboxes) ---
    (r"\bnc\s+.*-l", "Netcat listen mode (network exposure)"),
    (r"\bnetcat\s+.*-l", "Netcat listen mode (network exposure)"),
    (r"\bncat\s+", "Ncat network utility (potential tunneling)"),
    (r"\bsocat\s+", "Socat bidirectional relay (potential tunneling)"),
    # --- process termination (prevents agent self-destruction) ---
    (r"\bkill\s+", "Process termination"),
    (r"\bpkill\s+", "Process termination by name/pattern"),
    (r"\bkillall\s+", "Process termination by name"),
)

SUSPICIOUS_PATTERNS_COMPILED: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern, re.IGNORECASE), desc) for pattern, desc in _SUSPICIOUS_PATTERNS
)
