"""Extract model-readable prose from kanban task fields for the risk-refusal gate.

[INPUT]
- （无跨模块依赖；调用方传入 completion_criteria / handoff metadata 的原始值）

[OUTPUT]
- criteria_texts(criteria): prose parts of completion_criteria (plain string or semantic entries)
- metadata_texts(metadata): every string in a nested metadata mapping/list

[POS]
Kanban API 风控文本提取辅助：只挑出模型会读到的验收标准与移交元数据字符串，供 `reject_if_risky` 使用；畸形条件值
留给共享严格校验器拒绝，不在风控扫描阶段抛错。
"""

from __future__ import annotations


def criteria_texts(criteria: object) -> list[str]:
    """Prose parts of completion criteria: the plain string, or the ``semantic`` entries of the list form.

    ``shell`` entries are commands to run, not text a model reads, so they are not screened. Malformed values are left
    for the strict shared validator to reject instead of crashing the risk scan.
    """
    if isinstance(criteria, str):
        return [criteria]
    if isinstance(criteria, list):
        texts: list[str] = []
        for entry in criteria:
            if isinstance(entry, str):
                texts.append(entry)
            elif isinstance(entry, dict) and entry.get("type") == "semantic":
                value = entry.get("criteria")
                if isinstance(value, str):
                    texts.append(value)
        return texts
    return []


def metadata_texts(metadata: dict[str, object] | None) -> list[str]:
    """Every string a handoff ``metadata`` mapping holds, nested lists and mappings included.

    The next agent receives the handoff as JSON (``context_builder``), so each string in it is text a model reads.
    """
    texts: list[str] = []
    pending: list[object] = [metadata]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            texts.append(item)
        elif isinstance(item, dict):
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    return texts
