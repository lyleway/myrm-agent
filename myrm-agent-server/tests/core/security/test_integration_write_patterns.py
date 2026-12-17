"""Tests for server-layer integration write pattern registration and the Google Workspace table it registers.

The session fixture in ``tests/conftest.py`` registers the table as server startup does, so the detection tests below
read it behind every wrapper and separator the way a real command line reaches it.
"""

from __future__ import annotations

import pytest
from myrm_agent_harness.toolkits.code_execution.security.shell_command_analyzer import (
    has_escalate_threat,
    is_integration_mutation_command,
    register_integration_write_patterns,
)

from app.core.security.integration_write_patterns import (
    GOOGLE_WORKSPACE_INTEGRATION_WRITE_PATTERNS,
    register_server_integration_write_patterns,
)


def test_register_server_integration_write_patterns_idempotent() -> None:
    register_server_integration_write_patterns()
    register_server_integration_write_patterns()


def test_google_workspace_mutation_detected_after_registration() -> None:
    register_integration_write_patterns(GOOGLE_WORKSPACE_INTEGRATION_WRITE_PATTERNS)
    cmd = "python3 google_api.py gmail-send --to a@b.com"
    assert is_integration_mutation_command(cmd) is True


class TestIntegrationMutationDetection:
    def test_google_api_gmail_send(self) -> None:
        cmd = "python3 .claude/skills/google-workspace/scripts/google_api.py gmail-send --to a@b.com --subject Hi --body Hello"
        assert is_integration_mutation_command(cmd) is True
        threat = has_escalate_threat(cmd)
        assert threat is not None
        assert threat.category == "integration_mutation"

    def test_curl_post_googleapis(self) -> None:
        cmd = 'curl -X POST -H "Authorization: Bearer $GOOGLE_WORKSPACE_TOKEN" https://gmail.googleapis.com/gmail/v1/users/me/messages/send'
        assert is_integration_mutation_command(cmd) is True

    def test_readonly_calendar_today_not_mutation(self) -> None:
        cmd = "python3 .claude/skills/google-workspace/scripts/google_api.py calendar-today"
        assert is_integration_mutation_command(cmd) is False

    def test_curl_patch_and_url_then_put_are_mutations(self) -> None:
        """The order-independent method alternation: PATCH both orders, PUT after the URL."""
        assert is_integration_mutation_command(
            'curl -X PATCH -H "Authorization: Bearer $T" https://www.googleapis.com/calendar/v3/calendars/x/events/1'
        ) is True
        assert is_integration_mutation_command(
            'curl https://www.googleapis.com/calendar/v3/calendars/x/events/1 -X PATCH -d "x"'
        ) is True
        assert is_integration_mutation_command(
            "curl --request PATCH https://www.googleapis.com/drive/v3/files/1 -d x"
        ) is True
        assert is_integration_mutation_command(
            "curl https://www.googleapis.com/upload/drive/v3/files?uploadType=media -X PUT --data-binary @f"
        ) is True
        assert is_integration_mutation_command(
            "curl https://www.googleapis.com/drive/v3/files/1 -X DELETE"
        ) is True
        assert is_integration_mutation_command("curl https://www.googleapis.com/drive/v3/files?q=x") is False

    def test_imap_send_and_reply_are_mutations_reads_stay_clean(self) -> None:
        assert is_integration_mutation_command(
            "python3 .claude/skills/imap-smtp-email/scripts/email_manager.py send --to a@b.com"
        ) is True
        assert is_integration_mutation_command(
            "python3 .claude/skills/imap-smtp-email/scripts/email_manager.py reply --id 42"
        ) is True
        for read_cmd in (
            "python3 .claude/skills/imap-smtp-email/scripts/email_manager.py check",
            "python3 .claude/skills/imap-smtp-email/scripts/email_manager.py search --from a@b.com",
            "python3 .claude/skills/imap-smtp-email/scripts/email_manager.py read --id 7",
            "python3 .claude/skills/imap-smtp-email/scripts/email_manager.py mark-read --id 7",
        ):
            assert is_integration_mutation_command(read_cmd) is False, read_cmd

    def test_xurl_write_subcommands_and_raw_forms_are_mutations(self) -> None:
        for cmd in (
            'xurl post "launch day"',
            'xurl reply 12345 "thanks"',
            'xurl quote 12345 "q"',
            "xurl delete 12345",
            'xurl dm @friend "hi"',
            "xurl repost 12345",
            "xurl follow @someone",
            "xurl unfollow @someone",
            "xurl -X POST /2/tweets",
            "xurl -X DELETE /2/tweets/99",
        ):
            assert is_integration_mutation_command(cmd) is True, cmd
        for read_cmd in (
            'xurl search "news"',
            "xurl like 12345",
            "xurl bookmark 12345",
            "xurl mentions",
            "xurl auth login",
            "xurl -X GET /2/tweets/99",
        ):
            assert is_integration_mutation_command(read_cmd) is False, read_cmd

    def test_registered_writes_gain_social_irreversibility(self) -> None:
        from myrm_agent_harness.core.security.spend_governance import is_irreversible_social_action

        assert is_irreversible_social_action(
            "bash_code_execute_tool", {"command": "python3 google_api.py gmail-send --to a@b.com"}
        ) is True
        assert is_irreversible_social_action(
            "bash_code_execute_tool", {"command": "python3 email_manager.py send --to a@b.com"}
        ) is True
        assert is_irreversible_social_action("bash_code_execute_tool", {"command": 'xurl post "hi"'}) is True
        assert is_irreversible_social_action("bash_code_execute_tool", {"command": "ls"}) is False


_GMAIL_SEND = "python3 .claude/skills/google-workspace/scripts/google_api.py gmail-send --to a@b.com --subject Hi --body Hello"
_CALENDAR_TODAY = "python3 .claude/skills/google-workspace/scripts/google_api.py calendar-today"


class TestIntegrationMutationBehindWrappersAndSeparators:
    """An integration write is found in every command a line runs, however another command hands control to it."""

    @pytest.mark.parametrize(
        "template",
        [
            "echo start; {c}",
            "echo start;{c}",
            "{c};echo done",
            "{c}&&echo done",
            "ls | {c}",
            "sudo {c}",
            "env LANG=C {c}",
            "timeout 30 {c}",
            "for i in 1; do {c}; done",
            "if true; then {c}; fi",
        ],
    )
    def test_the_write_is_found(self, template: str) -> None:
        command = template.format(c=_GMAIL_SEND)

        assert is_integration_mutation_command(command) is True
        threat = has_escalate_threat(command)
        assert threat is not None
        assert threat.category == "integration_mutation"

    @pytest.mark.parametrize("quote", ["'", '"'])
    def test_the_write_is_found_in_a_script_handed_to_a_shell(self, quote: str) -> None:
        assert is_integration_mutation_command(f"bash -c {quote}{_GMAIL_SEND}{quote}") is True

    @pytest.mark.parametrize("template", ["echo start; {c}", "sudo {c}", "{c} && echo done", "bash -c '{c}'"])
    def test_a_read_only_call_is_no_mutation_whatever_wraps_it(self, template: str) -> None:
        assert is_integration_mutation_command(template.format(c=_CALENDAR_TODAY)) is False

    def test_text_that_only_mentions_the_write_is_no_mutation(self) -> None:
        assert is_integration_mutation_command(f"echo '{_GMAIL_SEND}'") is False
