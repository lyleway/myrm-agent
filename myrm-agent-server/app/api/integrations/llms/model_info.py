"""[INPUT]
- myrm_agent_harness.toolkits.llms.catalog::InferredCatalogFacts, infer_builtin_cloud_facts, model_info (POS: strict catalog & isolated built-in cloud inference)
- fastapi / pydantic (POS: route + schema primitives)

[OUTPUT]
- get_model_info_batch: capability lookup for a batch of models
- ModelCapabilities / ModelInfoBatchRequest
- _build_capabilities

[POS]
Model metadata endpoint. Each name is looked up strictly in the catalog first, then (only for
recognized built-in cloud providers) via isolated capability/window inference that never fabricates
pricing, prompt caching, or web search flags. Local and unmapped custom endpoints receive an empty
capability set rather than cross-provider guesses.
"""

from __future__ import annotations

from collections.abc import Mapping

from fastapi.responses import JSONResponse
from myrm_agent_harness.toolkits.llms.catalog import (
    InferredCatalogFacts,
    infer_builtin_cloud_facts,
    model_info,
)
from pydantic import BaseModel, Field

from app.core.utils.response_utils import success_response
from app.schemas.responses import StandardSuccessResponse

from .common import router


class ModelCapabilities(BaseModel):
    """模型能力信息"""

    supports_vision: bool = Field(default=False, description="是否支持视觉/图像输入")
    supports_function_calling: bool = Field(default=False, description="是否支持函数调用")
    supports_reasoning: bool = Field(default=False, description="是否支持推理")
    supports_web_search: bool = Field(default=False, description="是否支持网页搜索")
    supports_prompt_caching: bool = Field(default=False, description="是否支持提示词缓存")
    input_cost_per_token: float | None = Field(default=None, description="每个输入 token 的成本（美元）")
    output_cost_per_token: float | None = Field(default=None, description="每个输出 token 的成本（美元）")
    max_input_tokens: int | None = Field(default=None, description="最大输入 token 数")
    max_output_tokens: int | None = Field(default=None, description="最大输出 token 数")


class ModelInfoBatchRequest(BaseModel):
    """批量模型信息请求"""

    models: list[str] = Field(..., description="模型名称列表")


def _build_capabilities(info: Mapping[str, object]) -> ModelCapabilities:
    """从模型目录条目构建能力对象"""
    return ModelCapabilities.model_validate(
        {
            "supports_vision": bool(info.get("supports_vision")),
            "supports_function_calling": bool(info.get("supports_function_calling")),
            "supports_reasoning": bool(info.get("supports_reasoning")),
            "supports_web_search": bool(info.get("supports_web_search")),
            "supports_prompt_caching": bool(info.get("supports_prompt_caching")),
            "input_cost_per_token": info.get("input_cost_per_token"),
            "output_cost_per_token": info.get("output_cost_per_token"),
            "max_input_tokens": info.get("max_input_tokens"),
            "max_output_tokens": info.get("max_output_tokens"),
        }
    )


def _build_inferred_capabilities(inferred: InferredCatalogFacts) -> ModelCapabilities:
    """从内置云提供商隔离推断构建能力对象（绝不捏造价格、缓存、搜索或输出上限）。"""
    return ModelCapabilities(
        supports_vision=bool(inferred.supports_vision),
        supports_function_calling=bool(inferred.supports_function_calling),
        supports_reasoning=bool(inferred.supports_reasoning),
        max_input_tokens=inferred.max_input_tokens,
    )


@router.post("/model-info/batch", response_model=StandardSuccessResponse)
async def get_model_info_batch(request: ModelInfoBatchRequest) -> JSONResponse:
    """
    批量获取模型的能力信息（严格目录优先，已识别内置云提供商支持隔离推断；本地与未映射自定义端点不跨厂商猜窗）。

    Args:
        request: 包含模型名称列表的请求体

    Returns:
        模型能力信息字典 {model_name: capabilities}
    """
    result: dict[str, dict[str, object]] = {}

    for model in request.models:
        provider_hint = model.split("/", 1)[0].strip() if "/" in model else None
        strict = model_info(model, provider_hint)
        if strict:
            result[model] = _build_capabilities(strict).model_dump()
            continue

        inferred = infer_builtin_cloud_facts(model, provider_hint)
        if inferred is not None:
            result[model] = _build_inferred_capabilities(inferred).model_dump()
        else:
            result[model] = ModelCapabilities().model_dump()

    return success_response(data=result)
