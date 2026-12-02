"""LLM instance resolution for services and API layers (WebUI provider config).

[INPUT]
app.core.channel_bridge.config_loader (POS: WebUI 用户配置加载)
app.core.channel_bridge.model_resolver (POS: 路由模型名解析)

[OUTPUT]
- get_llm_for_user: 用户在 WebUI 配置的对话模型（非流式）；传入 ``temperature`` 时以它取代配置值
- get_optional_llm_for_user: 同一个模型；构建失败（如未配置 provider）时返回一个生成即抛 ``NotImplementedError`` 的占位模型

[POS]
服务层 LLM 访问入口；api.dependencies 仅 re-export。
"""

from __future__ import annotations

from langchain_core.language_models.chat_models import BaseChatModel


async def get_llm_for_user(model_id: str | None = None, *, temperature: float | None = None) -> BaseChatModel:
    """Return an LLM instance configured from WebUI provider settings.

    ``temperature`` replaces the configured one for callers that want the least run-to-run variation (a judge).
    """
    from myrm_agent_harness.toolkits.llms import llm_manager

    from app.core.channel_bridge.config_loader import load_user_configs
    from app.core.channel_bridge.model_resolver import (
        _normalize_model_name,
        resolve_model_config,
    )

    configs = await load_user_configs()

    if model_id:
        model_cfg = resolve_model_config(configs.providers_dict, model_override=model_id)
    else:
        raw_cfg = configs.model_cfg
        # Legacy ``default_model`` configs may carry provider prefixes the
        # transport cannot route (e.g. ``openai-like/xxx``); converge to standard form.
        normalized_model = _normalize_model_name(raw_cfg.model)
        model_cfg = raw_cfg if normalized_model == raw_cfg.model else raw_cfg.model_copy(update={"model": normalized_model})

    if temperature is not None:
        model_cfg = model_cfg.model_copy(update={"temperature": temperature})

    llm: BaseChatModel = await llm_manager.get_llm_from_config(
        model_cfg, streaming=False, api_keys=getattr(model_cfg, "api_keys", None)
    )
    return llm


async def get_optional_llm_for_user(model_id: str | None = None) -> BaseChatModel:
    """Return an LLM instance or a dummy model when provider config is missing."""
    try:
        return await get_llm_for_user(model_id)
    except Exception:
        from langchain_core.callbacks import CallbackManagerForLLMRun
        from langchain_core.language_models.chat_models import BaseChatModel
        from langchain_core.messages import BaseMessage
        from langchain_core.outputs import ChatResult

        class DummyChatModel(BaseChatModel):
            def _generate(
                self,
                messages: list[BaseMessage],
                stop: list[str] | None = None,
                run_manager: CallbackManagerForLLMRun | None = None,
                **kwargs: object,
            ) -> ChatResult:
                raise NotImplementedError("LLM is not configured")

            @property
            def _llm_type(self) -> str:
                return "dummy"

        return DummyChatModel()
