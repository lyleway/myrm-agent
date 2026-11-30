"""Data contracts of the session worktree API.

[INPUT]
- myrm_agent_harness.api.git_workspace::ChangeKind, DeliveryFailure (POS: what a changed file is, why a delivery step did not complete)
- app.services.workspace.session_worktree.gate::Unavailable (POS: why an action is refused to a connection)
- app.services.workspace.session_worktree.types::SkipReason, WorktreeState, IsolationResult (POS: what the service answers with)
- app.services.workspace.session_worktree.settings::WorktreeSetup (POS: the user's setup of a new copy)

[OUTPUT]
- WorktreeResponse / WorktreeStateResponse / WorktreeListResponse: the copies of a chat and where each stands
- IsolationResponse / SkippedRootResponse / SetupResultResponse: what isolating a chat did
- DiffScope / DiffResponse / FileDiffResponse: the changed files of a copy as text
- CommitRequest / CommitResponse / PushTargetResponse / PushRequest / PullRequestRequest / PullRequestResponse: delivery
- RemovalResponse: what removing a copy left behind
- SetupSettings / SetupSettingsResponse: the setup of a new copy as the user wrote it

[POS]
Field names are snake_case, like the terminal API this panel sits beside. Every reason a client has to tell apart is an
enum value, never text to parse.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated

from myrm_agent_harness.api.git_workspace import ChangedFile, ChangeKind, DeliveryFailure
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.database.dto import ChatWorktreeDTO
from app.services.workspace.session_worktree.gate import Unavailable
from app.services.workspace.session_worktree.settings import WorktreeSetup
from app.services.workspace.session_worktree.types import IsolationResult, SkipReason, WorktreeState


class _FromService(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class WorktreeResponse(_FromService):
    id: str
    source_root: str = Field(description="The repository's working tree the copy was cut from")
    path: str = Field(description="The copy's directory")
    branch: str
    base_branch: str | None = Field(description="The branch the repository had checked out when the copy was cut")
    base_commit: str = Field(description="The commit everything the chat changed is measured against")
    workspace_subpath: str | None = Field(description="Where the chat works inside the copy; null when it works elsewhere")


class ChangedFileResponse(_FromService):
    path: str
    kind: ChangeKind
    original_path: str | None


class WorktreeStateResponse(BaseModel):
    worktree: WorktreeResponse
    present: bool = Field(description="False when the copy's directory was deleted by hand")
    readable: bool = Field(description="False when git could not read the copy; nothing below is known then")
    head: str | None
    upstream: str | None
    ahead: int
    behind: int
    commits: int | None = Field(description="Commits made in the copy since it began")
    files: list[ChangedFileResponse] = Field(description="Files with changes that are not committed")
    files_truncated: bool


class WorktreeListResponse(BaseModel):
    worktrees: list[WorktreeStateResponse]
    delivery_unavailable: Unavailable | None = Field(
        description="Why this connection may not push or open a pull request, or null"
    )


class SkippedRootResponse(_FromService):
    root: str
    reason: SkipReason
    message: str


class SetupResultResponse(_FromService):
    copied: list[str]
    linked: list[str]
    skipped: list[str]
    command_ok: bool | None = Field(description="Null when no setup command ran")
    output_tail: str


class IsolationResponse(BaseModel):
    worktrees: list[WorktreeResponse]
    created: list[str] = Field(description="The ids of the copies made now; the others already existed")
    skipped: list[SkippedRootResponse]
    uncommitted_in_source: dict[str, int] = Field(
        description="Per repository, the uncommitted files its own folder holds that the new copy does not (it starts from the last commit)"
    )
    setup: dict[str, SetupResultResponse] = Field(description="What preparing each new copy did, by copy id")


class DiffScope(StrEnum):
    UNCOMMITTED = "uncommitted"
    SINCE_START = "since-start"


class FileDiffResponse(_FromService):
    path: str
    kind: ChangeKind
    original: str | None
    current: str | None
    binary: bool
    truncated: bool
    additions: int
    deletions: int


class DiffResponse(BaseModel):
    files: list[FileDiffResponse]
    more: bool = Field(description="True when more files changed than were read")


class CommitRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


class CommitResponse(_FromService):
    sha: str
    files: int


class PushTargetResponse(_FromService):
    remote: str
    url: str = Field(description="Where a push would go, without credentials")
    web_url: str | None


class PushRequest(BaseModel):
    expected_url: str = Field(min_length=1, max_length=2048, description="The url the person was shown and agreed to")


class PullRequestRequest(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    body: str = Field(default="", max_length=20000)
    base: str | None = Field(default=None, max_length=255, description="Defaults to the branch the copy was cut from")


class PullRequestResponse(_FromService):
    url: str | None
    compare_url: str | None = Field(description="Where to open the pull request by hand")
    reason: DeliveryFailure | None = Field(description="Why no pull request was opened, when none was")


class RemovalResponse(_FromService):
    kept_branch: str | None = Field(description="The branch left in the repository because it holds commits no other branch has")
    kept_commits: int


_Entry = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)]


class SetupSettings(BaseModel):
    copy_files: list[_Entry] = Field(default_factory=list, max_length=50, description="Untracked files to copy into a new copy")
    link_directories: list[_Entry] = Field(
        default_factory=list, max_length=50, description="Directories to link instead of copying"
    )
    command: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] | None = Field(
        default=None, description="A shell command to run in a new copy"
    )

    def to_setup(self) -> WorktreeSetup:
        return WorktreeSetup(copy=tuple(self.copy_files), link=tuple(self.link_directories), command=self.command or None)

    @classmethod
    def from_setup(cls, setup: WorktreeSetup) -> SetupSettings:
        return cls(copy_files=list(setup.copy), link_directories=list(setup.link), command=setup.command)


class SetupSettingsResponse(SetupSettings):
    command_unavailable: Unavailable | None = Field(
        default=None, description="Why this connection may not set the command, or null"
    )


def worktree_response(record: ChatWorktreeDTO) -> WorktreeResponse:
    return WorktreeResponse.model_validate(record)


def state_response(state: WorktreeState) -> WorktreeStateResponse:
    return WorktreeStateResponse(
        worktree=worktree_response(state.record),
        present=state.present,
        readable=state.readable,
        head=state.head,
        upstream=state.upstream,
        ahead=state.ahead,
        behind=state.behind,
        commits=state.commits,
        files=[_changed(file) for file in state.files],
        files_truncated=state.files_truncated,
    )


def _changed(file: ChangedFile) -> ChangedFileResponse:
    return ChangedFileResponse.model_validate(file)


def isolation_response(result: IsolationResult) -> IsolationResponse:
    return IsolationResponse(
        worktrees=[worktree_response(record) for record in result.worktrees],
        created=list(result.created),
        skipped=[SkippedRootResponse.model_validate(skipped) for skipped in result.skipped],
        uncommitted_in_source=result.uncommitted_in_source,
        setup={key: SetupResultResponse.model_validate(value) for key, value in result.setup.items()},
    )
