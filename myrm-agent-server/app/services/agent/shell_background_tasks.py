"""Read-only facade over harness registry + durable job store for GUI activity panel.

[INPUT]
- myrm_agent_harness.api.hooks::get_background_registry
- myrm_agent_harness.api.hooks::get_background_job_store (POS: BSDL Core ledger)

[OUTPUT]
- list_shell_background_tasks: Merge in-process + durable store rows
- cancel_shell_background_task: Kill a shell job by pid

[POS]
Server business layer. Exposes harness registry to REST without duplicating
process lifecycle logic. Durable metadata via BackgroundJobStore on Volume.
"""

from __future__ import annotations

from typing import Literal

from myrm_agent_harness.api.hooks import map_store_status_to_shell_task_status
from pydantic import BaseModel, Field, ValidationError

from app.platform_utils.workspace_session import to_rest_chat_id

ShellTaskStatus = Literal["running", "completed", "failed", "cancelled", "orphaned"]


class ShellPromptOption(BaseModel):
    """One explicitly answerable terminal option."""

    id: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=80)
    value: str = Field(min_length=0, max_length=32)
    submit: bool = True


class ShellPrompt(BaseModel):
    """Structured interactive terminal prompt extracted from a bounded tail."""

    kind: Literal["confirm", "choice", "action"]
    question: str = Field(min_length=1, max_length=200)
    options: list[ShellPromptOption] = Field(min_length=2, max_length=6)
    default_value: str | None = Field(default=None, max_length=32)


class ShellBackgroundTaskDTO(BaseModel):
    """Shell job row for merged /background-tasks API."""

    kind: Literal["shell"] = "shell"
    task_id: str
    job_id: str
    pid: int | None = None
    chat_id: str | None = None
    prompt: str
    status: ShellTaskStatus
    created_at: float
    completed_at: float | None = None
    result_preview: str | None = None
    progress_percent: int | None = None
    exit_code: int | None = None
    error_category: str | None = None
    vault_log_ref: str | None = None
    waiting_for_input: bool = False
    stdin_closed: bool = False
    interactive_prompt: ShellPrompt | None = None
    # Processes the job started that are still running although the job is over; the panel offers to stop them.
    leftover_processes: int = 0


def _map_shell_status(raw: str, exit_code: int | None) -> ShellTaskStatus:
    if raw == "running":
        return "running"
    if raw == "orphaned":
        return "orphaned"
    if raw == "killed":
        return "cancelled"
    if raw == "exited":
        if exit_code is not None and exit_code != 0:
            return "failed"
        return "completed"
    return "failed"


def _command_preview(command: str, *, max_len: int = 120) -> str:
    stripped = command.strip()
    if len(stripped) <= max_len:
        return stripped
    return stripped[: max_len - 3] + "..."


def _progress_from_info(last_progress: dict[str, object] | None) -> int | None:
    if last_progress is None:
        return None
    raw = last_progress.get("progress")
    if isinstance(raw, (int, float)):
        return int(raw)
    return None


def _redact_preview(text: str | None) -> str | None:
    if not text:
        return None
    from myrm_agent_harness.agent.security.redact import redact_sensitive_text

    return redact_sensitive_text(text)


def _vault_log_ref_from_store(job_id: str) -> str | None:
    from myrm_agent_harness.api.hooks import get_background_job_store

    store = get_background_job_store()
    if store is None:
        return None
    record = store.get_by_job_id(job_id)
    if record is None or not record.vault_log_ref:
        return None
    return record.vault_log_ref


def _coerce_interactive_prompt(value: object) -> ShellPrompt | None:
    """Return a validated prompt, or None for absent or malformed payloads."""
    if not isinstance(value, dict):
        return None
    try:
        return ShellPrompt.model_validate(value)
    except ValidationError:
        return None


def _prompt_lines_from_output(payload: object) -> list[str] | None:
    """Return bounded text lines from one output stream, or None when absent."""
    if not isinstance(payload, dict):
        return None
    stdout = payload.get("stdout")
    if isinstance(stdout, list):
        lines = [line for line in stdout[-12:] if isinstance(line, str)]
        if lines:
            return lines[-12:]
    stderr = payload.get("stderr")
    if isinstance(stderr, list):
        lines = [line for line in stderr[-12:] if isinstance(line, str)]
        if lines:
            return lines[-12:]
    return None


def _partial_line_for_live_task(registry: object, pid: int) -> str:
    """The unfinished last line of a live job: a prompt has no newline, so no output line holds it."""
    get_partial_line = getattr(registry, "get_partial_line", None)
    if not callable(get_partial_line):
        return ""
    try:
        text = get_partial_line(pid)
    except Exception:
        return ""
    return text if isinstance(text, str) else ""


def _interactive_prompt_for_live_task(registry: object, info: object) -> ShellPrompt | None:
    """Parse a structured prompt from bounded output and the unfinished last line, only for a waiting live job."""
    status = getattr(info, "status", None)
    waiting = bool(getattr(info, "waiting_for_input", False))
    pid = getattr(info, "pid", None)
    if status != "running" or not waiting or not isinstance(pid, int):
        return None
    get_output = getattr(registry, "get_output", None)
    if not callable(get_output):
        return None
    try:
        payload = get_output(pid, max_lines=12)
    except Exception:
        return None
    lines = _prompt_lines_from_output(payload) or []
    partial_line = _partial_line_for_live_task(registry, pid)
    if partial_line:
        lines = [*lines, partial_line]
    if not lines:
        return None

    from myrm_agent_harness.toolkits.code_execution.utils.log_distiller import (
        extract_terminal_prompt,
    )

    prompt = extract_terminal_prompt(lines)
    if prompt is None:
        return None
    return _coerce_interactive_prompt(prompt.to_dict())


def _row_from_registry_info(registry: object, info: object) -> ShellBackgroundTaskDTO:
    from myrm_agent_harness.api.hooks import BackgroundProcessInfo

    assert isinstance(info, BackgroundProcessInfo)
    status = _map_shell_status(info.status, info.exit_code)
    completed_at: float | None = None
    if status != "running":
        completed_at = info.finished_at
        # A kill marks the job before its reader records the end; the last progress report is the nearest time then.
        if completed_at is None and info.last_progress is not None:
            raw_ts = info.last_progress.get("updated_at")
            if isinstance(raw_ts, (int, float)):
                completed_at = float(raw_ts)

    tail = info.last_stdout_tail or info.last_stderr_tail
    preview = _redact_preview(tail[-1] if tail else None)

    return ShellBackgroundTaskDTO(
        task_id=f"shell:{info.job_id}",
        job_id=info.job_id,
        pid=info.pid,
        chat_id=to_rest_chat_id(info.session_id),
        prompt=_command_preview(info.command),
        status=status,
        created_at=info.started_at,
        completed_at=completed_at,
        result_preview=preview,
        progress_percent=_progress_from_info(info.last_progress),
        exit_code=info.exit_code,
        error_category=info.error_category,
        vault_log_ref=info.vault_log_ref or _vault_log_ref_from_store(info.job_id),
        waiting_for_input=info.waiting_for_input if status == "running" else False,
        stdin_closed=info.stdin_closed if status == "running" else False,
        leftover_processes=info.leftover_processes,
        interactive_prompt=(_interactive_prompt_for_live_task(registry, info) if status == "running" else None),
    )


def _row_from_store_record(record: object) -> ShellBackgroundTaskDTO:
    from myrm_agent_harness.api.hooks import BackgroundJobRecord

    assert isinstance(record, BackgroundJobRecord)
    status = map_store_status_to_shell_task_status(record.status, record.exit_code)
    return ShellBackgroundTaskDTO(
        task_id=f"shell:{record.job_id}",
        job_id=record.job_id,
        pid=record.pid,
        chat_id=to_rest_chat_id(record.session_id),
        prompt=_command_preview(record.command),
        status=status,
        created_at=record.started_at,
        completed_at=record.completed_at,
        result_preview=None,
        progress_percent=None,
        exit_code=record.exit_code,
        error_category=record.error_category,
        vault_log_ref=record.vault_log_ref,
    )


def list_shell_background_tasks() -> list[ShellBackgroundTaskDTO]:
    """Return tracked shell jobs from live registry merged with durable store."""
    from myrm_agent_harness.api.hooks import (
        get_background_job_store,
        get_background_registry,
    )

    registry = get_background_registry()
    merged: dict[str, ShellBackgroundTaskDTO] = {}

    for info in registry.list_processes():
        row = _row_from_registry_info(registry, info)
        merged[row.job_id] = row

    store = get_background_job_store()
    if store is not None:
        for record in store.list_recent(limit=200):
            if record.job_id in merged:
                live = merged[record.job_id]
                if live.vault_log_ref is None and record.vault_log_ref:
                    merged[record.job_id] = live.model_copy(update={"vault_log_ref": record.vault_log_ref})
                continue
            merged[record.job_id] = _row_from_store_record(record)

    rows = list(merged.values())
    rows.sort(key=lambda row: row.created_at, reverse=True)
    return rows


def find_shell_background_task(task_suffix: str) -> ShellBackgroundTaskDTO | None:
    """Resolve shell: task id suffix (job_id UUID hex)."""
    for row in list_shell_background_tasks():
        if row.job_id == task_suffix:
            return row
    return None


async def cancel_shell_background_task(pid: int) -> bool:
    """Kill a shell background job; returns False when pid is unknown."""
    from myrm_agent_harness.api.hooks import get_background_registry

    registry = get_background_registry()
    return await registry.kill(pid, force=False)


async def write_shell_background_stdin(
    pid: int,
    data: str,
    *,
    submit: bool = False,
    close: bool = False,
) -> dict[str, object]:
    """Write to a running shell background job stdin; returns harness status dict."""
    from myrm_agent_harness.api.hooks import get_background_registry

    registry = get_background_registry()
    return await registry.write_stdin(
        pid,
        data,
        append_newline=submit,
        close=close,
    )


def shell_registry_is_ephemeral() -> bool:
    """False when durable BackgroundJobStore is configured on Volume."""
    from myrm_agent_harness.api.hooks import get_background_job_store

    return get_background_job_store() is None
