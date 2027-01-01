"""Strict whole-string judge verdict parser for the kanban completion verifier.

[INPUT]
- （标准库 json；无跨模块依赖）

[OUTPUT]
- VerdictParseError, StrictJudgeVerdict, parse_strict_verdict

[POS]
看板核验器自建的严格单对象 JSON 解析层：仅接受整串一个对象，拒绝重复键、`NaN`/`Infinity`/`-Infinity`、
正文夹杂、多对象、尾逗号与 `json_repair`，并强类型校验 `done`/`reason`/可选 `comments`。共享的宽松解析 helper
保持原样，不在此复用。
"""

from __future__ import annotations

import json
from dataclasses import dataclass


class VerdictParseError(ValueError):
    """Raised when a judge reply is not one strict JSON verdict object."""


@dataclass(frozen=True, slots=True)
class StrictJudgeVerdict:
    """Validated judge verdict with native bool `done` and object-list comments."""

    done: bool
    reason: str
    comments: tuple[dict[str, object], ...] = ()


def _reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise VerdictParseError(f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def _reject_constant(token: str) -> object:
    raise VerdictParseError(f"non-standard JSON constant: {token}")


def parse_strict_verdict(raw: str) -> StrictJudgeVerdict:
    """Parse *raw* as exactly one strict JSON object and validate the verdict schema."""
    text = raw.strip() if isinstance(raw, str) else ""
    if not text:
        raise VerdictParseError("judge reply is empty")
    try:
        obj = json.loads(
            text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_constant,
        )
    except VerdictParseError:
        raise
    except json.JSONDecodeError as exc:
        raise VerdictParseError(f"judge reply is not one strict JSON object: {exc.msg}") from exc
    if not isinstance(obj, dict):
        raise VerdictParseError("judge reply must be a single JSON object")
    if "done" not in obj or type(obj["done"]) is not bool:
        raise VerdictParseError("verdict.done must be a native JSON boolean")
    if "reason" not in obj or not isinstance(obj["reason"], str):
        raise VerdictParseError("verdict.reason must be a string")
    comments: list[dict[str, object]] = []
    if "comments" in obj:
        raw_comments = obj["comments"]
        if not isinstance(raw_comments, list) or not all(isinstance(item, dict) for item in raw_comments):
            raise VerdictParseError("verdict.comments must be a list of objects")
        comments = [dict(item) for item in raw_comments]
    return StrictJudgeVerdict(done=obj["done"], reason=obj["reason"], comments=tuple(comments))
