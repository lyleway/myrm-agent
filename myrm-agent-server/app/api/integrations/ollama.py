"""
[INPUT]
- httpx::AsyncClient (POS: 调用方提供的 HTTP 客户端，决定超时与传输)
- app.services.config.onboarding::get_ollama_base_url (POS: 本机 Ollama 守护进程地址的唯一解析入口)

[OUTPUT]
- OLLAMA_PROBE_TIMEOUT_S: 单次探测请求的超时秒数
- OllamaModel: `/api/tags` 中的一条已安装模型
- OllamaShowMetadata: `/api/show` 解析出的运行期 `num_ctx`、理论上下文上限与能力
- parse_ollama_show_metadata: 从 `/api/show` 载荷解析运行期与理论窗口（绝不把理论上限当作已证实运行值）
- probe_ollama_models_metadata: 对限定数量的本机 Ollama 模型执行有界 `/api/show` 元数据探测
- list_ollama_models: 读取本机 Ollama 已安装模型，守护进程不可达时返回 None
- find_chat_model: 在已安装模型中找出首个既能对话又支持工具调用的本机模型
- router: `GET /chat-model`，为首页"使用本机 Ollama"一键连接挑出可用模型

[POS]
本机 Ollama 探测与一键连接端点。只读取用户已经装好的模型，不安装、不下载。
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import httpx
from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.core.utils.response_utils import success_response
from app.schemas.responses import StandardSuccessResponse
from app.services.config.onboarding import get_ollama_base_url

router = APIRouter()

OLLAMA_PROBE_TIMEOUT_S = 2.0

# 只核对列表靠前的模型：首个合格模型通常就在最前面，逐个 /api/show 的总耗时因此有上限。
_MAX_CAPABILITY_CHECKS = 5
_MAX_METADATA_PROBES = 8
_REQUIRED_CAPABILITIES = frozenset({"completion", "tools"})
_NUM_CTX_RE = re.compile(r"(?mi)^\s*num_ctx\s+(\d+)\b")


@dataclass(frozen=True, slots=True)
class OllamaModel:
    name: str
    # 云端转发模型（带 remote_host / remote_model）会把对话发往本机以外，不属于"本机 Ollama"。
    is_remote: bool


@dataclass(frozen=True, slots=True)
class OllamaShowMetadata:
    """Metadata parsed from Ollama ``/api/show`` keeping runtime ``num_ctx`` distinct from theoretical limits."""

    runtime_context_tokens: int | None = None
    theoretical_context_tokens: int | None = None
    supports_vision: bool | None = None
    supports_function_calling: bool | None = None
    supports_reasoning: bool | None = None

    def has_useful_data(self) -> bool:
        return any(
            value is not None
            for value in (
                self.runtime_context_tokens,
                self.theoretical_context_tokens,
                self.supports_vision,
                self.supports_function_calling,
                self.supports_reasoning,
            )
        )


def parse_ollama_show_metadata(payload: Mapping[str, object]) -> OllamaShowMetadata:
    """Parse runtime ``parameters.num_ctx``, architectural ``model_info.<arch>.context_length``, and capabilities.

    Unconfirmed theoretical context lengths are never promoted to ``runtime_context_tokens``.
    """
    runtime_ctx: int | None = None
    params = payload.get("parameters")
    if isinstance(params, str):
        # Ollama Modelfile inheritance emits base parameters before user overrides; last positive value wins.
        for match in _NUM_CTX_RE.finditer(params):
            parsed = int(match.group(1))
            if parsed > 0:
                runtime_ctx = parsed

    theoretical_ctx: int | None = None
    model_info = payload.get("model_info")
    if isinstance(model_info, Mapping):
        for key, value in model_info.items():
            if (
                isinstance(key, str)
                and key.endswith(".context_length")
                and isinstance(value, int)
                and not isinstance(value, bool)
                and value > 0
            ):
                theoretical_ctx = value
                break

    supports_vision: bool | None = None
    supports_function_calling: bool | None = None
    supports_reasoning: bool | None = None
    capabilities = payload.get("capabilities")
    if isinstance(capabilities, list):
        caps_set = {str(c).strip().lower() for c in capabilities if isinstance(c, str) and c.strip()}
        if caps_set:
            supports_vision = "vision" in caps_set
            supports_function_calling = "tools" in caps_set
            if "thinking" in caps_set or "reasoning" in caps_set:
                supports_reasoning = True

    return OllamaShowMetadata(
        runtime_context_tokens=runtime_ctx,
        theoretical_context_tokens=theoretical_ctx,
        supports_vision=supports_vision,
        supports_function_calling=supports_function_calling,
        supports_reasoning=supports_reasoning,
    )


async def probe_ollama_models_metadata(
    client: httpx.AsyncClient,
    base_url: str,
    model_names: Sequence[str],
    *,
    max_probes: int = _MAX_METADATA_PROBES,
) -> dict[str, OllamaShowMetadata]:
    """Run bounded ``/api/show`` metadata probes for local Ollama models (skipping cloud-routed models)."""
    clean_base = base_url.rstrip("/")
    if clean_base.endswith("/v1"):
        clean_base = clean_base[:-3].rstrip("/")
    if not clean_base or max_probes <= 0:
        return {}

    installed = await list_ollama_models(client, clean_base)
    remote_names = {m.name for m in installed if m.is_remote} if installed else set()

    candidates: list[str] = []
    seen: set[str] = set()
    for name in model_names:
        cleaned = name.strip()
        if not cleaned or cleaned in seen or cleaned in remote_names:
            continue
        seen.add(cleaned)
        candidates.append(cleaned)
        if len(candidates) >= max_probes:
            break

    results: dict[str, OllamaShowMetadata] = {}
    for model_name in candidates:
        try:
            response = await client.post(f"{clean_base}/api/show", json={"model": model_name})
            if response.status_code != 200:
                continue
            payload = response.json()
        except (httpx.HTTPError, ValueError):
            continue
        if not isinstance(payload, Mapping):
            continue
        parsed = parse_ollama_show_metadata(payload)
        if parsed.has_useful_data():
            results[model_name] = parsed
    return results


async def list_ollama_models(client: httpx.AsyncClient, base_url: str) -> list[OllamaModel] | None:
    """Return the installed models in the daemon's listing order, or None when the daemon cannot be reached."""
    try:
        response = await client.get(f"{base_url}/api/tags")
        if response.status_code != 200:
            return None
        payload = response.json()
    except (httpx.HTTPError, ValueError):
        return None

    entries = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(entries, list):
        return None
    return [
        OllamaModel(name=entry["name"], is_remote=bool(entry.get("remote_host") or entry.get("remote_model")))
        for entry in entries
        if isinstance(entry, dict) and isinstance(entry.get("name"), str)
    ]


async def find_chat_model(client: httpx.AsyncClient, base_url: str, models: Sequence[OllamaModel]) -> str | None:
    """Return the first local model that can chat and call tools, or None when none is known to.

    `/api/show` reports what a model can do under `capabilities`. Older daemons omit the field, and an omitted
    field counts as unknown rather than capable: connecting a model that cannot call tools breaks the first chat.
    """
    for model in [m for m in models if not m.is_remote][:_MAX_CAPABILITY_CHECKS]:
        try:
            response = await client.post(f"{base_url}/api/show", json={"model": model.name})
            if response.status_code != 200:
                continue
            payload = response.json()
        except (httpx.HTTPError, ValueError):
            continue

        capabilities = payload.get("capabilities") if isinstance(payload, dict) else None
        if isinstance(capabilities, list) and all(capability in capabilities for capability in _REQUIRED_CAPABILITIES):
            return model.name
    return None


class OllamaChatModelResponse(BaseModel):
    model: str | None = Field(default=None, description="能对话且支持工具调用的本机模型；没有合格模型时为空")
    base_url: str = Field(..., description="探测所用的 Ollama 地址，连接时作为该 provider 的 API 地址")


@router.get("/chat-model", response_model=StandardSuccessResponse)
async def get_ollama_chat_model() -> JSONResponse:
    """给首页一键连接挑出本机 Ollama 里首个能对话且支持工具调用的模型。

    Ollama 未运行、没有合格模型、或守护进程版本过旧（不报告 capabilities）时 model 为空，前端据此不显示按钮。
    """
    from app.config.deploy_mode import DeployMode, get_deploy_mode

    if get_deploy_mode() == DeployMode.SANDBOX:
        raise HTTPException(status_code=403, detail="Not available in SaaS mode")

    base_url = get_ollama_base_url()
    async with httpx.AsyncClient(timeout=OLLAMA_PROBE_TIMEOUT_S) as client:
        models = await list_ollama_models(client, base_url)
        chat_model = await find_chat_model(client, base_url, models) if models else None
    return success_response(data=OllamaChatModelResponse(model=chat_model, base_url=base_url).model_dump())
