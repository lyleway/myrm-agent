"""Business-layer integration write patterns for shell command analysis.

[INPUT]
- myrm_agent_harness.toolkits.code_execution.security::register_integration_write_patterns

[OUTPUT]
- GOOGLE_WORKSPACE_INTEGRATION_WRITE_PATTERNS: regex rules for Google Workspace mutations
- SKILL_INTEGRATION_WRITE_PATTERNS: regex rules for the prebuilt email and X-posting skills
- register_server_integration_write_patterns(): idempotent startup registration

[POS]
Server-side shell security extensions. Keeps vendor-specific rules out of harness. The Google
curl method rules are order-independent (method before or after the URL) and cover POST, PUT,
PATCH and DELETE so no method-order variant slips through again.
"""

from __future__ import annotations

from myrm_agent_harness.core.security.spend_governance import register_integration_write_social_check
from myrm_agent_harness.toolkits.code_execution.security.shell_command_analyzer import (
    is_integration_mutation_command,
    register_integration_write_patterns,
)

# One method alternation covers both orders and every mutating verb; the token rule stays
# (it serves the token-before-curl shape) but nothing else depends on it.
_CURL_METHOD = r"(?:-X|--request)\s*(?:POST|PUT|PATCH|DELETE)"

GOOGLE_WORKSPACE_INTEGRATION_WRITE_PATTERNS: tuple[tuple[str, str], ...] = (
    (
        r"google_api\.py\s+(gmail-send|gmail-reply|calendar-create|calendar-delete)\b",
        "Google Workspace write via skill script",
    ),
    (
        r"\bGOOGLE_WORKSPACE_TOKEN\b.*\bcurl\b.*\bgoogleapis\.com",
        "curl Google API with injected workspace token",
    ),
    (
        rf"\bcurl\b.*{_CURL_METHOD}.*\bgoogleapis\.com",
        "curl mutating Google API call",
    ),
    (
        rf"\bcurl\b.*\bgoogleapis\.com.*{_CURL_METHOD}",
        "curl mutating Google API call",
    ),
)

# Prebuilt-skill send surfaces: the IMAP mailer's send/reply and the X posting CLI's write
# subcommands and raw -X forms. Read-only commands (check, search, read, download, folders,
# mark-read, mark-unread; xurl like, bookmark, search, mentions, auth, bare GET) stay unlisted.
SKILL_INTEGRATION_WRITE_PATTERNS: tuple[tuple[str, str], ...] = (
    (
        r"email_manager\.py\s+(send|reply)\b",
        "IMAP skill email send/reply",
    ),
    (
        r"\bxurl\s+(?:post|reply|quote|delete|dm|repost|follow|unfollow)\b",
        "xurl write subcommand",
    ),
    (
        r"\bxurl\b.*(?:-X|--request)\s*(?:POST|PUT|DELETE)",
        "xurl raw mutating API call",
    ),
)

_registered = False


def register_server_integration_write_patterns() -> None:
    """Register Myrm product integration write patterns into the harness analyzer."""
    global _registered
    if _registered:
        return
    register_integration_write_patterns(GOOGLE_WORKSPACE_INTEGRATION_WRITE_PATTERNS)
    register_integration_write_patterns(SKILL_INTEGRATION_WRITE_PATTERNS)
    # Wire the analyzer's check into the social-irreversible predicate so registered
    # integration writes gain YOLO immunity and never-lifted allow-always blocking.
    register_integration_write_social_check(is_integration_mutation_command)
    _registered = True