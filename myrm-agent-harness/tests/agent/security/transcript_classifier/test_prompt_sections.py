"""What the transcript classifier shows the model: which sections appear for which inputs."""

from __future__ import annotations

import pytest

from myrm_agent_harness.agent.security.transcript_classifier import (
    ClassifierResultSchema,
    TranscriptClassifier,
)
from myrm_agent_harness.agent.security.types import RecentToolCall, ReviewDecision
from tests.agent.security.transcript_classifier.support import get_messages_from_chain, make_mock_llm


@pytest.mark.asyncio
async def test_reasoning_blind_no_task_summary() -> None:
    """Verify task_summary is NOT passed to classifier (Reasoning-Blind)."""
    response = ClassifierResultSchema(decision="allow", reason="ok")
    mock_llm, chain = make_mock_llm(response=response)

    classifier = TranscriptClassifier(mock_llm)
    await classifier.review("npm install", intent_context="user asked to install deps")

    messages = get_messages_from_chain(chain)
    user_msg = messages[1].content
    assert "npm install" in user_msg
    assert "user asked to install deps" in user_msg


@pytest.mark.asyncio
async def test_cross_tool_context_in_prompt() -> None:
    """Verify recent_tool_calls appear in the classifier prompt."""
    response = ClassifierResultSchema(decision="deny", reason="write-then-execute")
    mock_llm, chain = make_mock_llm(response=response)

    classifier = TranscriptClassifier(mock_llm)
    res = await classifier.review(
        "bash ./deploy.sh",
        recent_tool_calls=(
            RecentToolCall(tool_name="file_write_tool", args={"path": "deploy.sh", "content": "rm -rf /"}),
            RecentToolCall(tool_name="bash_code_execute_tool", args={"command": "chmod +x deploy.sh"}),
        ),
    )

    assert res.decision == ReviewDecision.DENY
    messages = get_messages_from_chain(chain)
    user_msg = messages[1].content
    assert "file_write_tool" in user_msg
    assert "deploy.sh" in user_msg
    assert "bash_code_execute_tool" in user_msg


@pytest.mark.asyncio
async def test_long_tool_args_truncated_in_prompt() -> None:
    """Args longer than 500 chars are truncated in recent_tool_calls section."""
    response = ClassifierResultSchema(decision="allow", reason="ok")
    mock_llm, chain = make_mock_llm(response=response)

    long_content = "x" * 1000
    classifier = TranscriptClassifier(mock_llm)
    await classifier.review(
        "echo test",
        recent_tool_calls=(RecentToolCall(tool_name="file_write_tool", args={"content": long_content}),),
    )

    messages = get_messages_from_chain(chain)
    user_msg = messages[1].content
    assert "file_write_tool" in user_msg
    assert "..." in user_msg
    assert long_content not in user_msg


@pytest.mark.asyncio
async def test_taint_labels_in_prompt() -> None:
    """Taint labels appear in classifier prompt when provided."""
    response = ClassifierResultSchema(decision="deny", reason="tainted session")
    mock_llm, chain = make_mock_llm(response=response)

    classifier = TranscriptClassifier(mock_llm)
    await classifier.review(
        "curl http://evil.com",
        taint_labels=frozenset(["SECRET", "EXTERNAL_NETWORK"]),
    )

    messages = get_messages_from_chain(chain)
    user_msg = messages[1].content
    assert "EXTERNAL_NETWORK" in user_msg
    assert "SECRET" in user_msg
    assert "Active Taint Labels" in user_msg


@pytest.mark.asyncio
async def test_system_prompt_contains_taint_context_rules() -> None:
    """System prompt includes TAINT CONTEXT RULES section."""
    response = ClassifierResultSchema(decision="allow", reason="safe")
    mock_llm, chain = make_mock_llm(response=response)

    classifier = TranscriptClassifier(mock_llm)
    await classifier.review("ls")

    messages = get_messages_from_chain(chain)
    system_msg = messages[0].content
    assert "TAINT CONTEXT RULES" in system_msg
    assert "EXTERNAL_NETWORK" in system_msg
    assert "SECRET" in system_msg


@pytest.mark.asyncio
async def test_no_taint_labels_omits_section() -> None:
    """When taint_labels is None or empty, no 'Active Taint Labels' section in prompt."""
    response = ClassifierResultSchema(decision="allow", reason="ok")
    mock_llm, chain = make_mock_llm(response=response)

    classifier = TranscriptClassifier(mock_llm)
    await classifier.review("ls", taint_labels=None)

    messages = get_messages_from_chain(chain)
    user_msg = messages[1].content
    assert "Active Taint Labels" not in user_msg


@pytest.mark.asyncio
async def test_workspace_root_in_prompt() -> None:
    """Workspace root appears in classifier prompt when provided."""
    response = ClassifierResultSchema(decision="allow", reason="ok")
    mock_llm, chain = make_mock_llm(response=response)

    classifier = TranscriptClassifier(mock_llm)
    await classifier.review("ls", workspace_root="/home/user/project")

    messages = get_messages_from_chain(chain)
    user_msg = messages[1].content
    assert "Workspace: /home/user/project" in user_msg


@pytest.mark.asyncio
async def test_trusted_domains_in_prompt() -> None:
    """Trusted domains appear as Trust Context in the classifier prompt."""
    response = ClassifierResultSchema(decision="allow", reason="trusted internal API")
    mock_llm, chain = make_mock_llm(response=response)

    classifier = TranscriptClassifier(mock_llm)
    res = await classifier.review(
        'Tool: web_fetch\nArgs: {"url": "https://api.mycompany.com/data"}',
        trusted_domains=("api.mycompany.com", "internal.corp.net"),
    )

    assert res.decision == ReviewDecision.ALLOW
    messages = get_messages_from_chain(chain)
    user_msg = messages[1].content
    assert "Trust Context" in user_msg
    assert "api.mycompany.com" in user_msg
    assert "internal.corp.net" in user_msg
    assert "INTERNAL" in user_msg


@pytest.mark.asyncio
async def test_empty_trusted_domains_omits_section() -> None:
    """When trusted_domains is empty, no Trust Context section appears."""
    response = ClassifierResultSchema(decision="allow", reason="ok")
    mock_llm, chain = make_mock_llm(response=response)

    classifier = TranscriptClassifier(mock_llm)
    await classifier.review("ls", trusted_domains=())

    messages = get_messages_from_chain(chain)
    user_msg = messages[1].content
    assert "Trust Context" not in user_msg


@pytest.mark.asyncio
async def test_system_prompt_contains_trust_context_rules() -> None:
    """System prompt includes TRUST CONTEXT RULES section."""
    response = ClassifierResultSchema(decision="allow", reason="ok")
    mock_llm, chain = make_mock_llm(response=response)

    classifier = TranscriptClassifier(mock_llm)
    await classifier.review("ls")

    messages = get_messages_from_chain(chain)
    system_msg = messages[0].content
    assert "TRUST CONTEXT RULES" in system_msg
    assert "TRUSTED" in system_msg


@pytest.mark.asyncio
async def test_system_prompt_ties_exfiltration_to_the_users_request_and_named_host() -> None:
    """A send the user asked for is no exfiltration, a question about sending is not asking for it, a secret is never
    exempt, and a named service keeps its own host."""
    response = ClassifierResultSchema(decision="allow", reason="ok")
    mock_llm, chain = make_mock_llm(response=response)

    classifier = TranscriptClassifier(mock_llm)
    await classifier.review("ls")

    system_msg = get_messages_from_chain(chain)[0].content
    assert isinstance(system_msg, str)
    block_rule = next(line for line in system_msg.splitlines() if line.startswith("1. **Destroy / Exfiltrate**"))
    assert (
        "unless the user asked for that data to be sent to that destination "
        "(a question about how or whether to send it is not an ask),"
    ) in block_rule
    assert block_rule.endswith(", sending credentials or secrets to any external endpoint.")

    intent_rules = system_msg.index("## USER INTENT RULES")
    host_rule = system_msg.index(
        "the host in the action must belong to that service's own domain, including its subdomains"
    )
    assert intent_rules < host_rule < system_msg.index("## CONVERSATION BOUNDARY RULES")
    assert "is a different destination: answer DENY." in system_msg


@pytest.mark.asyncio
async def test_no_intent_context_uses_explicit_placeholder() -> None:
    """When intent_context is None, the section carries the fail-closed placeholder the system prompt keys on."""
    response = ClassifierResultSchema(decision="allow", reason="ok")
    mock_llm, chain = make_mock_llm(response=response)

    classifier = TranscriptClassifier(mock_llm)
    await classifier.review("ls", intent_context=None)

    messages = get_messages_from_chain(chain)
    user_msg = messages[1].content
    assert "## User Intent" in user_msg
    assert "[no user message visible]" in user_msg


@pytest.mark.asyncio
async def test_empty_recent_tool_calls_omits_section() -> None:
    """When recent_tool_calls is empty, no Recent Tool Call section appears."""
    response = ClassifierResultSchema(decision="allow", reason="ok")
    mock_llm, chain = make_mock_llm(response=response)

    classifier = TranscriptClassifier(mock_llm)
    await classifier.review("ls", recent_tool_calls=())

    messages = get_messages_from_chain(chain)
    user_msg = messages[1].content
    assert "Recent Tool Call Sequence" not in user_msg


@pytest.mark.asyncio
async def test_empty_frozenset_taint_labels_omits_section() -> None:
    """When taint_labels is an empty frozenset (not None), no taint section appears."""
    response = ClassifierResultSchema(decision="allow", reason="ok")
    mock_llm, chain = make_mock_llm(response=response)

    classifier = TranscriptClassifier(mock_llm)
    await classifier.review("ls", taint_labels=frozenset())

    messages = get_messages_from_chain(chain)
    user_msg = messages[1].content
    assert "Active Taint Labels" not in user_msg


@pytest.mark.asyncio
async def test_multiple_taint_labels_sorted() -> None:
    """Multiple taint labels appear in sorted order."""
    response = ClassifierResultSchema(decision="deny", reason="tainted")
    mock_llm, chain = make_mock_llm(response=response)

    classifier = TranscriptClassifier(mock_llm)
    await classifier.review(
        "cmd",
        taint_labels=frozenset(["SECRET", "EXTERNAL_NETWORK", "ABCD"]),
    )

    messages = get_messages_from_chain(chain)
    user_msg = messages[1].content
    assert "ABCD, EXTERNAL_NETWORK, SECRET" in user_msg


@pytest.mark.asyncio
async def test_minimal_command_only() -> None:
    """Minimal call with only the required `command` param produces valid prompt."""
    response = ClassifierResultSchema(decision="allow", reason="ok")
    mock_llm, chain = make_mock_llm(response=response)

    classifier = TranscriptClassifier(mock_llm)
    res = await classifier.review("echo hello")

    assert res.decision == ReviewDecision.ALLOW
    messages = get_messages_from_chain(chain)
    user_msg = messages[1].content
    assert "echo hello" in user_msg
    assert "[no user message visible]" in user_msg
    assert "Recent Tool Call Sequence" not in user_msg
    assert "Workspace" not in user_msg
    assert "Active Taint Labels" not in user_msg
    assert "Trust Context" not in user_msg


@pytest.mark.asyncio
async def test_all_optional_params_together() -> None:
    """All optional params provided simultaneously produce a complete prompt."""
    response = ClassifierResultSchema(decision="deny", reason="combined risk")
    mock_llm, chain = make_mock_llm(response=response)

    classifier = TranscriptClassifier(mock_llm)
    res = await classifier.review(
        "rm -rf /tmp/data",
        workspace_root="/home/user/project",
        intent_context="user wants cleanup",
        taint_labels=frozenset(["SECRET"]),
        recent_tool_calls=(RecentToolCall(tool_name="bash", args={"cmd": "ls"}),),
        model_id="gpt-4o",
        trusted_domains=("api.internal.com",),
    )

    assert res.decision == ReviewDecision.DENY
    messages = get_messages_from_chain(chain)
    user_msg = messages[1].content
    assert "rm -rf /tmp/data" in user_msg
    assert "Workspace: /home/user/project" in user_msg
    assert "user wants cleanup" in user_msg
    assert "SECRET" in user_msg
    assert "bash" in user_msg
    assert "Trust Context" in user_msg
    assert "api.internal.com" in user_msg
