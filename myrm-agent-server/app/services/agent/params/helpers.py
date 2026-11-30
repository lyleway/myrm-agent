"""[INPUT]
- app.core.security.privacy_settings::PrivacyAgentParams (POS: 隐私参数契约)
- .models::AgentRequest, MultimodalQuery (POS: 请求模型)

[OUTPUT]
- _requested_privacy_params / _extract_code_execution_network / _declared_capabilities
- _extract_text_from_query / _append_text_to_query

[POS]
参数转换辅助函数：提取请求自带的隐私字段，合并多份安全配置声明的能力名，从多模态 query 中取纯文本，
以及向 query 追加服务端上下文块而不改动传入的对象。
"""

from __future__ import annotations

import logging

from app.core.security.privacy_settings import PrivacyAgentParams

from .models import AgentRequest, MultimodalQuery

logger = logging.getLogger(__name__)


def _requested_privacy_params(request: AgentRequest) -> PrivacyAgentParams:
    """The privacy fields a request itself carries.

    The web chat sends the whole policy while protection is on. A field the client did not send, the two actions
    included, is left out, so the persisted settings fill it in; an explicit off, or an explicit deep-scan choice, is
    kept as the client's.
    """
    params: PrivacyAgentParams = {}
    if request.privacy_enabled:
        params["privacy_enabled"] = True
        if request.privacy_s2_action is not None:
            params["privacy_s2_action"] = request.privacy_s2_action
        if request.privacy_s3_action is not None:
            params["privacy_s3_action"] = request.privacy_s3_action
        if request.privacy_custom_keywords_s2 is not None:
            params["privacy_custom_keywords_s2"] = request.privacy_custom_keywords_s2
        if request.privacy_custom_keywords_s3 is not None:
            params["privacy_custom_keywords_s3"] = request.privacy_custom_keywords_s3
        if request.privacy_custom_patterns_s2 is not None:
            params["privacy_custom_patterns_s2"] = request.privacy_custom_patterns_s2
        if request.privacy_custom_patterns_s3 is not None:
            params["privacy_custom_patterns_s3"] = request.privacy_custom_patterns_s3
        if request.privacy_sensitive_tools_s2 is not None:
            params["privacy_sensitive_tools_s2"] = request.privacy_sensitive_tools_s2
        if request.privacy_sensitive_tools_s3 is not None:
            params["privacy_sensitive_tools_s3"] = request.privacy_sensitive_tools_s3
    elif "privacy_enabled" in request.model_fields_set:
        params["privacy_enabled"] = False
    if request.privacy_deep_scan is not None:
        params["privacy_deep_scan"] = request.privacy_deep_scan
    return params


def _extract_code_execution_network(
    personal_settings_dict: dict[str, object] | None,
) -> bool | None:
    """Extract code execution network permission from personalSettings.

    Returns None when no user preference is set (use server default).
    """
    if not personal_settings_dict:
        return None
    value = personal_settings_dict.get("codeExecutionAllowNetwork")
    if isinstance(value, bool):
        return value
    return None


def _declared_capabilities(*security_configs: dict[str, object] | None) -> set[str]:
    """Capability names declared by any of the given security config dicts."""
    declared: set[str] = set()
    for security in security_configs:
        raw = security.get("capabilities") if security else None
        if isinstance(raw, list):
            declared.update(c for c in raw if isinstance(c, str))
    return declared


def _extract_text_from_query(query: MultimodalQuery) -> str:
    """Extract plain text from a multimodal query for DB storage and hygiene checks."""
    if isinstance(query, str):
        return query
    texts = []
    for part in query:
        if isinstance(part, dict) and part.get("type") == "text":
            text = part.get("text")
            if isinstance(text, str):
                texts.append(text)
    return " ".join(texts)


def _append_text_to_query(query: MultimodalQuery, text: str, *, separator: str = "") -> MultimodalQuery:
    """Return ``query`` with ``text`` appended; the object passed in is never modified.

    The stored first-turn draft of the user message keeps ``request.query`` itself as its original input, so an
    in-place edit here would write the server-side context blocks into the persisted message.
    ``separator`` joins ``text`` to the text it follows; a part appended on its own carries ``text`` alone.
    """
    if isinstance(query, str):
        return query + separator + text
    for index, part in enumerate(query):
        existing = part.get("text")
        if part.get("type") == "text" and isinstance(existing, str):
            return [*query[:index], {**part, "text": existing + separator + text}, *query[index + 1 :]]
    return [*query, {"type": "text", "text": text}]
