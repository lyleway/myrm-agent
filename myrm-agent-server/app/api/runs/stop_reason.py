"""Stop-reason normalization for Unified Runs Hub.

[INPUT]
- app.api.runs.schemas::RunStatus, RunStopReason (POS: unified run status enum, stop reason response model)
- app.core.agent.stop_reason (POS: stored shape of a stop reason)
- Cron/Kanban/Shell metadata and error strings

[OUTPUT]
- extract_stop_reason_from_metadata helper
- stop_reason_from_error / stop_reason_from_shell_task inference
- to_run_stop_reason: the stored shape parsed into the response model

[POS]
Pure normalization layer shared by GET /runs aggregation fetchers.
"""

from __future__ import annotations

from app.api.runs.schemas import RunStatus, RunStopReason
from app.core.agent.stop_reason import normalize_stop_reason, step_item_text


def to_run_stop_reason(stored: dict[str, object] | None) -> RunStopReason | None:
    """Parse a stop reason of the stored shape into the response model (``None`` stays ``None``)."""
    return None if stored is None else RunStopReason.model_validate(stored)


def extract_stop_reason_from_metadata(metadata: dict[str, object] | None) -> dict[str, object] | None:
    if metadata is None:
        return None
    direct = normalize_stop_reason(metadata.get("stopReason"))
    if direct is not None:
        return direct
    steps_obj = metadata.get("progressSteps")
    if not isinstance(steps_obj, list):
        return None
    for step_obj in reversed(steps_obj):
        if not isinstance(step_obj, dict):
            continue
        step_key = step_obj.get("step_key")
        if step_key == "iteration_limit_reached":
            message = "Iteration limit reached"
            step_text = step_item_text(step_obj.get("items"))
            if step_text:
                message = f"Iteration limit reached ({step_text})"
            return {
                "code": "iteration_limit_reached",
                "category": "limit",
                "message": message,
            }
    return None


def stop_reason_from_error(error: str | None, status: RunStatus) -> dict[str, object] | None:
    """The stop reason an error text and a status give: a timeout, a cancel or a plain error.

    The text never names an engine limit: a tool or an upstream error can quote a limit sentence, and a real limit
    reaches a run as the ``stopReason`` its ``engine_limit_reached`` event stored.
    """
    if status == "timed_out":
        return {
            "code": "timed_out",
            "category": "limit",
            "message": error.strip() if isinstance(error, str) and error.strip() else "Execution timed out",
        }
    if status == "cancelled":
        return {
            "code": "user_cancelled",
            "category": "cancelled",
            "message": error.strip() if isinstance(error, str) and error.strip() else "Run cancelled",
        }
    if not error:
        return None
    error_text = error.strip()
    if not error_text:
        return None
    return {
        "code": "error",
        "category": "error",
        "message": error_text,
    }


def stop_reason_from_shell_task(task: object, status: RunStatus) -> dict[str, object] | None:
    if status in {"running", "ok"}:
        return None
    error_category_obj = getattr(task, "error_category", None)
    error_category = error_category_obj if isinstance(error_category_obj, str) and error_category_obj else None
    preview_obj = getattr(task, "result_preview", None)
    preview = preview_obj.strip() if isinstance(preview_obj, str) and preview_obj.strip() else None
    payload: dict[str, object]
    if status == "cancelled":
        payload = {
            "code": "user_cancelled",
            "category": "cancelled",
            "message": preview or "Shell task cancelled",
        }
    else:
        payload = {
            "code": "error",
            "category": "error",
            "message": preview or "Shell task failed",
        }
    if error_category is not None:
        payload["detail"] = {"error_category": error_category}
    return payload
