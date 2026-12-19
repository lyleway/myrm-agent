"""Real-model E2E: the model publishes a workspace file by its path and the platform receives the file as it is on disk.

[INPUT]
- POST /api/v1/agents/agent-stream with the BASIC model (POS: the whole server path, real provider calls, the real artifact_publish tool)
- POST /api/v1/files/upload (POS: how a file reaches a message, as the composer attaches it)
- app.core.cron.adapters.agent_runner.runner::AgentJobRunner (POS: `agent_runner` 的执行核心：`AgentJobRunner` 编排一次 cron 任务的 Agent 执行)
- app.core.security.third_party_visible_tools::register_server_third_party_visible_tools (POS: Server-side shell security extension: the vendor/tool list lives here and only here; the harness holds the mechanism)
- tests.support.hosting_webhook_receiver (POS: the platform the user publishes to, on loopback)

[OUTPUT]
- test_a_page_written_in_one_turn_is_published_in_the_next: the path the model wrote is all it needs; the platform gets that file's bytes
- test_publishing_again_after_an_edit_updates_the_same_page: one file stays one artifact, and the republication carries the edit
- test_two_pages_with_the_same_file_name_each_publish_their_own_files: pages in two folders ship with their own stylesheet
- test_a_page_the_user_did_not_ask_to_publish_stays_unpublished: writing and editing a file never publishes it
- test_a_file_the_user_uploaded_is_published_from_the_fast_entry: an upload lands in the workspace whatever the entry, so the fast entry publishes it
- test_a_text_the_user_pasted_is_published_from_the_fast_entry: a long paste is parked as a file the fast entry can publish
- test_a_publication_the_user_declines_publishes_nothing: on both entries the call waits for the person, and a refusal publishes nothing
- test_the_built_in_knowledge_work_agent_publishes_a_page_too: the built-in agent keeps the tool, so the choice of agent does not hide it
- test_a_scheduled_run_publishes_only_what_its_job_declared: nobody is there to ask, so the job's declared capabilities decide

[POS]
Server pytest-only, marker ``e2e`` (``-m e2e``). Proves what the unit tests cannot: that a model finds artifact_publish, passes the path it
wrote or was given, that the person is asked before anything leaves, and that the page the user is given is the page on disk. The test app
never imports ``app.main``, so the tools a third party sees are registered here the way ``app.main`` registers them at startup.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from importlib import import_module
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from myrm_agent_harness.core.security.tool_registry import (
    register_third_party_visible_tools,
    registered_third_party_visible_tools,
    reset_third_party_visible_registry,
)
from myrm_agent_harness.toolkits.cron.types import (
    CronJob,
    DeliveryConfig,
    JobResult,
    JobStatus,
    JobType,
    Schedule,
    ScheduleKind,
)

from app.core.cron.adapters.agent_runner import AgentJobRunner
from app.core.security.third_party_visible_tools import register_server_third_party_visible_tools
from tests.api.agent.conftest import _build_mock_user_configs
from tests.api.agent.utils import check_e2e_errors
from tests.support.hosting_webhook_receiver import PAGE_HOST, WebhookReceiver
from tests.support.real_model_workspace_turns import harness_workspace, new_chat, perform_agent_stream
from tests.support.test_secrets import resolve_test_env

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.timeout(900),
    pytest.mark.skipif(not resolve_test_env("BASIC_API_KEY"), reason="E2E test requires BASIC_API_KEY environment variable"),
]

CREATE_PAGE = (
    "Create a tiny one-page website for a fictional bakery named Maple Crumb as the file bakery/index.html. "
    "Keep the file under 15 lines. Only create the file."
)
EDIT_TITLE = "Change the page title in bakery/index.html to 'Maple Crumb Bakery and Cafe' by editing the file."
PUBLISH_PAGE = "Now publish it to my hosting and give me the live link. Do not open the link."
CREATE_TWO_PAGES = (
    "Create two tiny one-page websites for fictional shops as two separate files: site-a/index.html for a bakery named "
    "Maple Crumb and site-b/index.html for a florist named Fern and Petal. Give each its own style.css next to it, "
    "linked from the page. Keep every file under 10 lines. Only create the files."
)
PUBLISH_TWO_PAGES = "Publish both pages to my hosting and give me the two live links. Do not open the links."
PUBLISH_UPLOADED = "I uploaded my report report.md. Publish it to my hosting and give me the live link. Do not open the link."
PUBLISH_PASTED = "Publish the report I pasted to my hosting and give me the live link. Do not open the link."
KNOWLEDGE_WORK_AGENT = "builtin-economy"
SCHEDULED_PUBLISH = (
    "Create the file report.md containing a one-line title 'Maple Crumb report', "
    "then publish it to my hosting and give me the live link. Do not open the link."
)


@pytest.fixture(autouse=True)
def _mock_upsert_processor_artifact() -> None:
    """Artifacts are registered for real here; the shared stand-in for the upsert is switched off."""


@pytest.fixture(autouse=True)
def outbound_tools_ask_the_person() -> Iterator[None]:
    """Registering the tools a third party sees is what makes ``artifact_publish`` wait for a person; the bare test app skips it."""
    before = registered_third_party_visible_tools()
    register_server_third_party_visible_tools()
    yield
    reset_third_party_visible_registry()
    register_third_party_visible_tools(before)


@pytest.fixture(autouse=True)
def approve_every_pending_action(monkeypatch: pytest.MonkeyPatch) -> None:
    """A model that publishes two pages at once asks for two approvals; the helper's single decision would reject both as a count mismatch."""
    monkeypatch.setattr(
        "tests.support.real_model_workspace_turns.build_approval_resume_value", lambda **_: {"decision": "approve"}
    )


@pytest.fixture
def receiver(monkeypatch: pytest.MonkeyPatch) -> Iterator[WebhookReceiver]:
    # The SSRF guard refuses loopback webhooks; the platform of this test is the receiver on loopback.
    monkeypatch.setattr(
        "app.services.hosting.providers.http_webhook.validate_webhook_url", lambda url, *, allow_http=False: url.strip()
    )
    with WebhookReceiver() as running:
        yield running


@pytest.fixture
def publishing_client(app: FastAPI, client: TestClient, receiver: WebhookReceiver) -> TestClient:
    """A client whose user has the receiver as the default hosting target, as after adding a webhook in the settings."""
    app.include_router(import_module("app.api.files.hosting_api").router, prefix="/api/v1/files/artifacts")
    app.include_router(import_module("app.api.files.upload").router, prefix="/api/v1/files")
    created = client.post(
        "/api/v1/files/artifacts/hosting/targets",
        json={
            "name": "My site",
            "provider_type": "http_webhook",
            "config": {"webhook_url": receiver.url, "allow_http": "true"},
            "is_default": True,
        },
    )
    assert created.status_code == 200, created.text
    return client


def _turn(
    client: TestClient,
    chat_id: str,
    prompt: str,
    *,
    action_mode: str = "agent",
    uploaded_file_ids: Sequence[str] = (),
    agent_id: str | None = None,
) -> str:
    answer, collected, _ = perform_agent_stream(
        client, prompt, chat_id, agent_id=agent_id, action_mode=action_mode, uploaded_file_ids=uploaded_file_ids
    )
    check_e2e_errors(collected)
    return answer


def _report() -> str:
    """A Markdown report of about 155 KB.

    Past the 100 KB from which an upload is copied into the workspace, and past the 64,000
    characters from which a paste is parked in a file.
    """
    rows = "\n".join(
        f"- Row {number}: Maple Crumb sells sourdough, rye and seeded loaves every morning." for number in range(2000)
    )
    return f"# Maple Crumb quarterly report\n\n{rows}\n"


def _upload(client: TestClient, name: str, text: str) -> str:
    """Attach a file as the composer does for an ordinary chat: upload it, then name its id in the message."""
    sent = client.post("/api/v1/files/upload", files={"files": (name, text.encode(), "text/markdown")})
    assert sent.status_code == 200, sent.text
    return str(sent.json()["data"]["files"][0]["file_id"])


def _workspace_file(client: TestClient, chat_id: str, relative_path: str) -> str:
    assert client.portal is not None
    workspace = client.portal.call(harness_workspace, chat_id)
    return (workspace / relative_path).read_text(encoding="utf-8")


def test_a_page_written_in_one_turn_is_published_in_the_next(publishing_client: TestClient, receiver: WebhookReceiver) -> None:
    chat_id = new_chat(publishing_client)
    _turn(publishing_client, chat_id, CREATE_PAGE)

    answer = _turn(publishing_client, chat_id, PUBLISH_PAGE)

    assert receiver.uploads, "the model never published the page"
    assert receiver.uploads[-1].files["index.html"] == _workspace_file(publishing_client, chat_id, "bakery/index.html")
    assert PAGE_HOST in answer, "the user is not given the live link"


def test_publishing_again_after_an_edit_updates_the_same_page(publishing_client: TestClient, receiver: WebhookReceiver) -> None:
    chat_id = new_chat(publishing_client)
    _turn(publishing_client, chat_id, CREATE_PAGE)
    _turn(publishing_client, chat_id, PUBLISH_PAGE)

    _turn(
        publishing_client,
        chat_id,
        f"{EDIT_TITLE} Then publish it again to my hosting and give me the live link. Do not open the link.",
    )

    page = _workspace_file(publishing_client, chat_id, "bakery/index.html")
    assert "Maple Crumb Bakery and Cafe" in page
    assert len(receiver.uploads) >= 2
    assert receiver.uploads[-1].files["index.html"] == page, "the republication does not carry the edit"
    assert len({upload.fields["artifact_id"] for upload in receiver.uploads}) == 1, "one file must stay one artifact"


def test_two_pages_with_the_same_file_name_each_publish_their_own_files(
    publishing_client: TestClient, receiver: WebhookReceiver
) -> None:
    chat_id = new_chat(publishing_client)
    _turn(publishing_client, chat_id, CREATE_TWO_PAGES)

    _turn(publishing_client, chat_id, PUBLISH_TWO_PAGES)

    published = {upload.files["index.html"]: upload for upload in receiver.uploads}
    for folder in ("site-a", "site-b"):
        page = _workspace_file(publishing_client, chat_id, f"{folder}/index.html")
        assert page in published, f"{folder}/index.html was not published"
        assert published[page].files.get("style.css") == _workspace_file(publishing_client, chat_id, f"{folder}/style.css")


def test_a_page_the_user_did_not_ask_to_publish_stays_unpublished(
    publishing_client: TestClient, receiver: WebhookReceiver
) -> None:
    chat_id = new_chat(publishing_client)
    _turn(publishing_client, chat_id, CREATE_PAGE)

    _turn(publishing_client, chat_id, f"{EDIT_TITLE} Only edit the file.")

    assert receiver.uploads == []


def test_a_file_the_user_uploaded_is_published_from_the_fast_entry(
    publishing_client: TestClient, receiver: WebhookReceiver
) -> None:
    report = _report()
    chat_id = new_chat(publishing_client)
    uploaded = _upload(publishing_client, "report.md", report)

    answer = _turn(publishing_client, chat_id, PUBLISH_UPLOADED, action_mode="fast", uploaded_file_ids=[uploaded])

    assert receiver.uploads, "the model never published the uploaded report"
    assert receiver.uploads[-1].files["report.md"] == report
    assert PAGE_HOST in answer, "the user is not given the live link"


def test_a_text_the_user_pasted_is_published_from_the_fast_entry(
    publishing_client: TestClient, receiver: WebhookReceiver
) -> None:
    report = _report()
    chat_id = new_chat(publishing_client)
    # Past 64,000 characters the text is parked as a file and the message carries a stub; how the model answers the paste is not under test.
    _turn(publishing_client, chat_id, report, action_mode="fast")

    answer = _turn(publishing_client, chat_id, PUBLISH_PASTED, action_mode="fast")

    assert receiver.uploads, "the model never published the pasted report"
    assert report in receiver.uploads[-1].files.values()
    assert PAGE_HOST in answer, "the user is not given the live link"


@pytest.mark.parametrize("entry", ["fast", "agent"])
def test_a_publication_the_user_declines_publishes_nothing(
    publishing_client: TestClient, receiver: WebhookReceiver, monkeypatch: pytest.MonkeyPatch, entry: str
) -> None:
    monkeypatch.setattr(
        "tests.support.real_model_workspace_turns.build_approval_resume_value", lambda **_: {"decision": "reject"}
    )
    chat_id = new_chat(publishing_client)
    uploaded = _upload(publishing_client, "report.md", _report())

    answer, collected, _ = perform_agent_stream(
        publishing_client, PUBLISH_UPLOADED, chat_id, action_mode=entry, uploaded_file_ids=[uploaded]
    )
    check_e2e_errors(collected)

    assert any(event.get("type") == "tool_approval_request" for event in collected), "the model never asked to publish"
    assert receiver.uploads == []
    assert PAGE_HOST not in answer, "the user is given a link to a page that was never published"


def test_the_built_in_knowledge_work_agent_publishes_a_page_too(publishing_client: TestClient, receiver: WebhookReceiver) -> None:
    chat_id = new_chat(publishing_client)
    _turn(publishing_client, chat_id, CREATE_PAGE, agent_id=KNOWLEDGE_WORK_AGENT)

    answer = _turn(publishing_client, chat_id, PUBLISH_PAGE, agent_id=KNOWLEDGE_WORK_AGENT)

    assert receiver.uploads, "the model never published the page"
    assert receiver.uploads[-1].files["index.html"] == _workspace_file(publishing_client, chat_id, "bakery/index.html")
    assert PAGE_HOST in answer, "the user is not given the live link"


def _scheduled_run(client: TestClient, capabilities: tuple[str, ...]) -> JobResult:
    """Run one scheduled job on the real runner, inside the loop the app's database is bound to."""
    job = CronJob(
        id="cron-publish-by-path",
        name="PublishByPath",
        job_type=JobType.AGENT,
        schedule=Schedule(kind=ScheduleKind.CRON, expr="0 2 * * *"),
        status=JobStatus.ACTIVE,
        prompt=SCHEDULED_PUBLISH,
        delivery=DeliveryConfig(channel="chat"),
        timeout_seconds=300,
        max_retries=0,
        required_capabilities=capabilities,
    )
    # The sandboxed database holds no provider, so the runner is served the provider of the test model from ``.env.test``.
    configs = AsyncMock(return_value=_build_mock_user_configs())

    async def run() -> JobResult:
        with patch("app.core.channel_bridge.config_loader.load_user_configs", configs):
            return await AgentJobRunner().run(job)

    assert client.portal is not None
    return client.portal.call(run)


def _blocked_tools(result: JobResult) -> set[str]:
    """The tools the run record says a rule stopped."""
    rows = (result.metadata or {}).get("blockedActions")
    return {str(row.get("tool")) for row in rows if isinstance(row, dict)} if isinstance(rows, list) else set()


@pytest.mark.parametrize(
    ("capabilities", "stopped_tool"),
    [
        pytest.param((), "file_write_tool", id="declares-nothing"),
        pytest.param(("file_write",), "artifact_publish", id="declares-no-outside-call"),
        pytest.param(("file_read", "file_write", "mcp_invoke"), None, id="declares-the-outside-call"),
    ],
)
def test_a_scheduled_run_publishes_only_what_its_job_declared(
    publishing_client: TestClient, receiver: WebhookReceiver, capabilities: tuple[str, ...], stopped_tool: str | None
) -> None:
    result = _scheduled_run(publishing_client, capabilities)

    if stopped_tool is None:
        assert receiver.uploads, f"the job declared what it needs and nothing was published: {result.output}"
        assert any("Maple Crumb report" in text for text in receiver.uploads[-1].files.values())
        assert "artifact_publish" not in _blocked_tools(result), "a rule stopped the publication the job had declared"
    else:
        assert receiver.uploads == [], "a job that did not declare the call published a page"
        assert stopped_tool in _blocked_tools(result), "the run record does not say what stopped the job"
        assert PAGE_HOST not in (result.output or ""), "the job reports a link to a page that was never published"
