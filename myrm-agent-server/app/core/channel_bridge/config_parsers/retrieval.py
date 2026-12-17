"""[INPUT]
- app.core.channel_bridge.config_parsers.common::_PROVIDER_API_BASES (POS: channel_bridge 配置解析包的子模块；由 __init__.py 聚合导出。)
- app.core.channel_bridge.model_resolver::_to_route_model_id (POS: Aggregate exit of the model resolver package; import path unchanged.)

[OUTPUT]
- extract_embedding_config: Extract the EmbeddingConfig from the frontend's retrieval config.

[POS]
channel_bridge 配置解析包的子模块；只服务 retrieval 配置。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.core.channel_bridge.config_parsers.common import _PROVIDER_API_BASES
from app.core.channel_bridge.model_resolver import _to_route_model_id

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.retriever.embedding.factory import EmbeddingConfig


def extract_embedding_config(retrieval_dict: dict[str, object] | None) -> "EmbeddingConfig | None":
    """Extract the EmbeddingConfig from the frontend's retrieval config.

    Only returns a config when embeddingApplied is true and apiKey is present.
    Converts provider+model to the routed ``provider/model`` form and fills in the provider's default API base.
    """
    from myrm_agent_harness.toolkits.retriever.embedding.factory import EmbeddingConfig

    if not retrieval_dict or not retrieval_dict.get("embeddingApplied"):
        return None

    raw = retrieval_dict.get("embeddingConfig")
    if not isinstance(raw, dict):
        return None

    api_key = raw.get("apiKey")
    if not api_key or not isinstance(api_key, str):
        return None

    provider = str(raw.get("provider", ""))
    model = str(raw.get("model", ""))
    if not model:
        return None

    api_base = str(raw.get("apiBase") or _PROVIDER_API_BASES.get(provider, "")) or None
    return EmbeddingConfig(model=_to_route_model_id(provider, model), api_key=api_key, api_base=api_base)
