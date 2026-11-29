"""Personal settings value schema (``personalSettings``) and the metadata the settings screen builds forms from.

[INPUT]
pydantic::BaseModel (POS: 数据验证基础类)
app.schemas.theme_profile::ThemeProfileRecipeModel (POS: 主题配方校验)

[OUTPUT]
PersonalSettingsConfigValue: 个人偏好设置的强类型校验 Schema（保存时按它的 dump 存储，没声明的键不会存下来）

[POS]
Omni-Config 的 personalSettings 值模型。设置页持久化的每个键都必须声明在这里：``tests/architecture/test_personal_settings_keys_parity.py``
把前端 ``PersonalSettingsConfigValue`` 接口里的键与本模型逐个核对。服务端自己从已存的值里读取的键（如 ``sessionPolicy``）
同样要声明，否则保存时被丢掉，读取方永远收不到。
"""

from typing import Literal

from pydantic import BaseModel, Field, field_validator
from pydantic.config import JsonDict

from app.schemas.theme_profile import ThemeProfileRecipeModel

# The field of a privacy routing preference that holds the endpoint key (``privacyRoutingSecret`` stores it sealed).
_SEALED_ROUTING_KEY = "localApiKey"


def _personal_settings_field[T](
    section: str,
    *,
    default: T,
    description: str,
    group: str = "basic",
    visible_if: str | None = None,
    requires_field: str | None = None,
) -> T:
    """A ``Field`` carrying the x-ui-section / x-ui-group metadata Schema-Driven UI filters on.

    Typed as the default's own type, the way pydantic types ``Field``, so the annotated attribute keeps its declared type.
    """
    json_schema_extra: JsonDict = {"x-ui-section": section}
    if section == "preferences":
        json_schema_extra["x-ui-group"] = group
    if visible_if is not None:
        json_schema_extra["x-ui-visible-if"] = visible_if
    if requires_field is not None:
        json_schema_extra["x-ui-requires-field"] = requires_field
    return Field(default=default, description=description, json_schema_extra=json_schema_extra)


class PersonalSettingsConfigValue(BaseModel):
    """个人偏好设置"""

    systemInstructions: str = _personal_settings_field("personalization", default="", description="系统指令")
    fetchRawWebpage: bool = _personal_settings_field("preferences", default=False, description="获取原始网页", group="advanced")
    extractDocumentText: bool = _personal_settings_field(
        "preferences",
        default=True,
        description="Extract text from PDF/Office attachments before sending to the model",
        group="advanced",
    )
    generateSearchSuggestions: bool = _personal_settings_field("preferences", default=True, description="生成搜索建议")
    enableCostEstimation: bool = _personal_settings_field(
        "preferences", default=True, description="启用成本估算", visible_if="local"
    )
    enableCacheBreakNotification: bool = _personal_settings_field(
        "preferences",
        default=False,
        description="启用缓存中断通知",
        group="advanced",
        visible_if="local",
        requires_field="enableCostEstimation",
    )
    showContextUsage: bool = _personal_settings_field(
        "preferences", default=True, description="显示上下文使用率", visible_if="local"
    )
    reasoningDisplayMode: Literal["off", "collapsed", "inline"] = _personal_settings_field(
        "preferences",
        default="collapsed",
        description="思考过程展示方式",
    )
    enableMemory: bool = _personal_settings_field("memory", default=False, description="启用记忆")
    memoryRequireConfirmation: bool = _personal_settings_field("memory", default=False, description="记忆需要确认")
    enableMemoryAutoExtraction: bool = _personal_settings_field("memory", default=True, description="启用记忆自动提取")
    memoryEnableConversationSearch: bool = _personal_settings_field(
        "memory",
        default=False,
        description="启用历史会话搜索工具（conversation_search）",
    )
    preCompactEnabled: bool = _personal_settings_field(
        "memory", default=True, description="Recall relevant memories into the context right before it is compacted"
    )
    preCompactBudgetTokens: int = _personal_settings_field(
        "memory", default=1500, description="Token budget of the memories recalled before the context is compacted"
    )
    enableAutoTitleGeneration: bool = _personal_settings_field("preferences", default=True, description="启用自动生成标题")
    webTtsProvider: Literal["browser", "elevenlabs", "fish_audio", "minimax", "edge"] = _personal_settings_field(
        "voice", default="browser", description="Web TTS 提供商"
    )
    timezone: str = _personal_settings_field("personalization", default="", description="时区")
    locale: str | None = _personal_settings_field("personalization", default=None, description="语言")
    activeThemeProfileId: str | None = _personal_settings_field(
        "personalization",
        default="official-default",
        description="当前工作区主题 Profile ID",
    )
    themeProfiles: list[ThemeProfileRecipeModel] | None = _personal_settings_field(
        "personalization",
        default=None,
        description="自定义 Theme Profile 列表（metadata only）",
    )
    themeFontOverride: str | None = _personal_settings_field(
        "personalization",
        default=None,
        description="主题字体覆盖（inter/system/atkinson）",
    )
    enableWebNotifications: bool = _personal_settings_field("notifications", default=True, description="启用 Web 通知")
    enableCompletionSound: bool = _personal_settings_field("notifications", default=True, description="启用完成提示音")
    notificationDeliveries: list[dict[str, object]] | None = _personal_settings_field(
        "notifications", default=None, description="通知投递配置"
    )
    # Their own section: the notifications form renders every boolean in "notifications", and these two have no
    # label in the screen's translations.
    enableIdleApprovalNotification: bool = _personal_settings_field(
        "approvals", default=True, description="Alert when a tool approval is requested while the window is in the background"
    )
    approvalNotificationSound: bool = _personal_settings_field(
        "approvals", default=True, description="Play a sound with the alert for an approval requested in the background"
    )
    privacyEnabled: bool | None = _personal_settings_field("security", default=None, description="启用隐私保护")
    privacyS2Action: str | None = _personal_settings_field("security", default=None, description="隐私 S2 动作")
    privacyS3Action: str | None = _personal_settings_field("security", default=None, description="隐私 S3 动作")
    privacyDeepScan: bool | None = _personal_settings_field(
        "security",
        default=None,
        description="启用 LLM 深度 PII 扫描（非结构化 PII 检测与假名化）",
    )
    privacyRouting: dict[str, object] | None = _personal_settings_field(
        "security",
        default=None,
        description="Privacy routing preference: local model and endpoint, S2/S3 strategies, fallback (its key is sealed in privacyRoutingSecret)",
    )
    privacyCustomKeywordsS2: list[str] | None = _personal_settings_field(
        "security", default=None, description="隐私 S2 自定义关键词"
    )
    privacyCustomKeywordsS3: list[str] | None = _personal_settings_field(
        "security", default=None, description="隐私 S3 自定义关键词"
    )
    privacyCustomPatternsS2: list[str] | None = _personal_settings_field(
        "security", default=None, description="隐私 S2 自定义正则"
    )
    privacyCustomPatternsS3: list[str] | None = _personal_settings_field(
        "security", default=None, description="隐私 S3 自定义正则"
    )
    privacySensitiveToolsS2: list[str] | None = _personal_settings_field("security", default=None, description="隐私 S2 敏感工具")
    privacySensitiveToolsS3: list[str] | None = _personal_settings_field("security", default=None, description="隐私 S3 敏感工具")
    codeExecutionAllowNetwork: bool = _personal_settings_field(
        "preferences",
        default=True,
        description="代码执行允许网络访问",
        group="advanced",
        visible_if="local",
    )
    enableEvalLab: bool = _personal_settings_field(
        "preferences",
        default=False,
        description="启用评测实验室",
        group="advanced",
        visible_if="local",
    )
    smoothStreamEnabled: bool = _personal_settings_field(
        "preferences", default=True, description="启用平滑流输出", group="advanced"
    )
    suggestWorkflowMode: bool = _personal_settings_field(
        "preferences", default=False, description="智能建议工作流模式", group="advanced"
    )
    autoContinueInterruptedTurns: bool = _personal_settings_field(
        "preferences",
        default=True,
        description="Auto-resume interrupted turns after crash",
        group="advanced",
    )
    enterpriseTlsCompat: bool = _personal_settings_field(
        "preferences",
        default=False,
        description="Enterprise network compatibility (relaxes strict TLS, trusts the OS cert store; for corporate proxies)",
        group="advanced",
    )
    publicIngressBaseUrl: str = _personal_settings_field("system", default="", description="公网 Ingress 地址")
    imageGeneration: dict[str, object] | None = _personal_settings_field(
        "media", default=None, description="图像生成工具的选择（模型、回退模型、默认尺寸、超时、重试）"
    )
    videoGeneration: dict[str, object] | None = _personal_settings_field(
        "media", default=None, description="视频生成工具的选择（提供商、模型、回退提供商、超时）"
    )
    # Read by the channel bridge (``extract_session_policy``) as the default for every IM peer; an agent's own policy
    # overrides it. No settings screen writes it, so the routes are its only way in.
    sessionPolicy: dict[str, object] | None = _personal_settings_field(
        "channels",
        default=None,
        description="IM 渠道的默认会话重置策略（模式、每日重置时刻、空闲分钟数、重置时是否通知）",
    )

    @field_validator("privacyRouting")
    @classmethod
    def _keep_the_endpoint_key_out_of_this_row(cls, routing: dict[str, object] | None) -> dict[str, object] | None:
        """The local endpoint's key lives in its own sealed row; a client still sending it here would store it in plaintext."""
        if routing is None:
            return None
        return {name: value for name, value in routing.items() if name != _SEALED_ROUTING_KEY}
