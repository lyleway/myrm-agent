"""Which parameters of the ``cron_manage`` tool an ``update`` applies.

The tool declares one signature for all eight actions. An ``update`` reads 17 of its 37 parameters
(``UPDATE_PARAMS``), a new task is the only reader of another 17 (``CREATE_ONLY_PARAMS``), and three only pick the
action and the task (``SELECTOR_PARAMS``). A call that reaches ``update`` with a parameter it does not read, or with
nothing to change, would leave the task as it was and still be answered with success, so ``update_refusal`` turns
it into an error the model can act on before the task is touched.

[INPUT]
- (none: pure functions over the arguments of one call)

[OUTPUT]
- SELECTOR_PARAMS / UPDATE_PARAMS / CREATE_ONLY_PARAMS: the parameters of the tool, each in exactly one of them (a
  test fails for a parameter that is in none)
- update_refusal: the reason an ``update`` call is refused, or None when it changes something

[POS]
Scope half of the ``cron_manage`` tool's ``update``: the rule that an edit is answered with success only when one of
its parameters changes the task. Kept apart from the actions so the table of who reads what is one place, readable and
testable without a ``CronManager``.
"""

from __future__ import annotations

from collections.abc import Mapping

SELECTOR_PARAMS = ("action", "job_id", "name_filter")

UPDATE_PARAMS = (
    "prompt",
    "command",
    "model",
    "name",
    "cron_expr",
    "every_minutes",
    "at",
    "tz",
    "max_fires",
    "expires_after",
    "context_from",
    "monitor_type",
    "monitor_enabled",
    "session_mode",
    "required_capabilities",
    "tools_allowed",
    "skill_ids",
)

CREATE_ONLY_PARAMS = (
    "reminder",
    "webhook_url",
    "failure_webhook_url",
    "recurring_confirmed",
    "active_start",
    "active_end",
    "active_tz",
    "blueprint",
    "blueprint_values",
    "stream_url",
    "stream_protocol",
    "stream_filter_json_path",
    "stream_filter_regex",
    "stream_headers",
    "poll_url",
    "poll_json_path",
    "poll_interval_seconds",
)

_ALL_PARAMS = (*SELECTOR_PARAMS, *UPDATE_PARAMS, *CREATE_ONLY_PARAMS)
# ``tz`` only says how a time of the same call is read, so it changes nothing by itself.
_CHANGES = tuple(name for name in UPDATE_PARAMS if name != "tz")
_TZ_COMPANIONS = ("cron_expr", "every_minutes", "at", "expires_after")
# The confirmation a recurring schedule needs when it is created; next to a change it does no harm.
_HARMLESS_ON_UPDATE = frozenset({"recurring_confirmed"})


def _is_set(value: object) -> bool:
    """Whether the model filled the parameter: the tool reads an empty or blank text, ``False`` and 0 or less as unset."""
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, bool):
        return value
    return isinstance(value, int) and value > 0


def update_refusal(args: Mapping[str, object]) -> str | None:
    """The reason an ``update`` call changes nothing, as the text the model sees, or None when it changes something.

    ``args`` holds the arguments of the call by parameter name. A call that sets a parameter ``update`` does not read is
    refused as a whole, so none of its other fields is applied while the model believes all of them were.
    """
    filled = {name for name in _ALL_PARAMS if _is_set(args.get(name))}
    ignored = [name for name in CREATE_ONLY_PARAMS if name in filled and name not in _HARMLESS_ON_UPDATE]
    if ignored:
        return (
            f"update does not apply {', '.join(ignored)}: they are set only when a task is created (action='add'), "
            "so nothing was changed. Omit them to edit the other fields; to change them, add a new task and remove "
            "this one (its run history is removed with it)."
        )
    if "tz" in filled and filled.isdisjoint(_TZ_COMPANIONS):
        return (
            f"tz is accepted only together with {', '.join(_TZ_COMPANIONS[:-1])} or {_TZ_COMPANIONS[-1]}, and it does "
            "not move the schedule a task already has, so nothing was changed. To move a task to another time zone, "
            "send its cron_expr (or at) again together with tz."
        )
    if filled.isdisjoint(_CHANGES):
        return f"Nothing to update: pass at least one of {', '.join(_CHANGES)}."
    return None
