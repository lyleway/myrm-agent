"""Strict `completion_criteria` parser shared by task create/update and execution verification.

[INPUT]
- （标准库 dataclasses；无跨模块依赖）

[OUTPUT]
- CriteriaValidationError, ParsedCriteria, parse_criteria, _parse_criteria, reject_criteria_metadata_override

[POS]
`completion_criteria` 的单一严格校验层：区分 `None`（未配置）与显式空值/混合坏项（整组拒绝），把验证规则同时用于
创建、更新与执行期核验，并拒绝通过 metadata / metadata_patch 覆写条件。
"""

from __future__ import annotations

from dataclasses import dataclass

CRITERIA_METADATA_KEY = "completion_criteria"
_ALLOWED_SHELL_KEYS = frozenset({"type", "command", "timeout_seconds"})
_ALLOWED_SEMANTIC_KEYS = frozenset({"type", "criteria"})


class CriteriaValidationError(ValueError):
    """Raised when configured completion_criteria is empty, blank or contains any invalid item."""


@dataclass(frozen=True, slots=True)
class ParsedCriteria:
    """Normalized shell configs and semantic texts extracted from validated criteria."""

    shell_configs: tuple[dict[str, object], ...] = ()
    semantic_texts: tuple[str, ...] = ()

    @property
    def configured(self) -> bool:
        return bool(self.shell_configs or self.semantic_texts)


def _parse_shell_item(item: dict[str, object], index: int) -> dict[str, object]:
    unknown = set(item) - _ALLOWED_SHELL_KEYS
    if unknown:
        raise CriteriaValidationError(
            f"completion_criteria[{index}] has unsupported shell field(s): {', '.join(sorted(unknown))}"
        )
    command = item.get("command")
    if not isinstance(command, str) or not command.strip():
        raise CriteriaValidationError(f"completion_criteria[{index}].command must be a non-blank string")
    normalized: dict[str, object] = {"type": "shell", "command": command.strip()}
    if "timeout_seconds" in item:
        timeout = item["timeout_seconds"]
        if not isinstance(timeout, int) or isinstance(timeout, bool) or timeout <= 0:
            raise CriteriaValidationError(
                f"completion_criteria[{index}].timeout_seconds must be a positive integer"
            )
        normalized["timeout_seconds"] = timeout
    return normalized


def _parse_semantic_item(item: dict[str, object], index: int) -> str:
    unknown = set(item) - _ALLOWED_SEMANTIC_KEYS
    if unknown:
        raise CriteriaValidationError(
            f"completion_criteria[{index}] has unsupported semantic field(s): {', '.join(sorted(unknown))}"
        )
    criteria = item.get("criteria")
    if not isinstance(criteria, str) or not criteria.strip():
        raise CriteriaValidationError(f"completion_criteria[{index}].criteria must be a non-blank string")
    return criteria.strip()


def parse_criteria(raw: object) -> ParsedCriteria:
    """Validate *raw* strictly and return normalized shell/semantic views.

    ``None`` means no criteria configured. Any string/list form, once explicitly provided, must be non-empty and
    every item must be valid; a single bad item rejects the whole group. ``[]``, ``""`` and whitespace-only values
    are explicit empty values and are rejected rather than treated as unconfigured.
    """
    if raw is None:
        return ParsedCriteria()
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            raise CriteriaValidationError("completion_criteria string must not be blank")
        return ParsedCriteria(semantic_texts=(text,))
    if not isinstance(raw, list):
        raise CriteriaValidationError("completion_criteria must be a string, a list, or null")
    if not raw:
        raise CriteriaValidationError("completion_criteria list must not be empty")

    shell_configs: list[dict[str, object]] = []
    semantic_texts: list[str] = []
    for index, item in enumerate(raw):
        if isinstance(item, str):
            text = item.strip()
            if not text:
                raise CriteriaValidationError(f"completion_criteria[{index}] must not be blank")
            semantic_texts.append(text)
            continue
        if not isinstance(item, dict):
            raise CriteriaValidationError(
                f"completion_criteria[{index}] must be a criterion object or non-blank string"
            )
        crit_type = item.get("type")
        if crit_type == "shell":
            shell_configs.append(_parse_shell_item(item, index))
        elif crit_type == "semantic":
            semantic_texts.append(_parse_semantic_item(item, index))
        else:
            raise CriteriaValidationError(
                f"completion_criteria[{index}].type must be 'shell' or 'semantic'"
            )
    return ParsedCriteria(tuple(shell_configs), tuple(semantic_texts))


def _parse_criteria(raw: object) -> tuple[list[dict[str, object]], list[str]]:
    """Compatibility tuple view of :func:`parse_criteria` used by verifier/tests."""
    parsed = parse_criteria(raw)
    return list(parsed.shell_configs), list(parsed.semantic_texts)


def reject_criteria_metadata_override(container: dict[str, object] | None, *, field_name: str) -> None:
    """Reject any attempt to smuggle `completion_criteria` through metadata or metadata_patch."""
    if container is not None and CRITERIA_METADATA_KEY in container:
        raise ValueError(
            f"completion_criteria cannot be set or overwritten through {field_name}; "
            "use the completion_criteria field instead"
        )
