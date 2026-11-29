"""配置 API 数据模型

[INPUT] pydantic::BaseModel (POS: 数据验证基础类)
[OUTPUT] ConfigSetRequest: 配置保存请求模型
[OUTPUT] ConfigRecord: 配置记录响应模型
[OUTPUT] SearchServiceConfigItem: 搜索服务单条配置（slug/priority/selectable 校验）
[OUTPUT] SearchServicesConfigValue: 搜索服务配置集合（enabled priority 唯一性校验）
[OUTPUT] OMNI_CONFIG_MODELS: Omni-Config 域配置模型映射字典
[POS] 配置服务 API 数据模型层。定义请求、响应结构以及 Omni-Config 强类型校验 Schema。
"""

from typing import Literal, Self

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.personal_settings import PersonalSettingsConfigValue

ConfigKey = Literal[
    "providers",
    "defaultModelConfig",
    "customModelInfo",
    "chatSettings",
    "personalSettings",
    "privacyRoutingSecret",
    "mcpServers",
    "orgMcpServers",
    "searchServices",
    "commands",
    "retrieval",
    "channels",
    "voice",
    "securityConfig",
    "feishuCredentials",
    "dingtalkCredentials",
    "slackCredentials",
    "qqCredentials",
    "discordCredentials",
    "wecomCredentials",
    "wecomAibotCredentials",
    "wechatCredentials",
    "wechatOfficialCredentials",
    "teamsCredentials",
    "matrixCredentials",
    "telegramCredentials",
    "googlechatCredentials",
    "whatsappCredentials",
    "smsCredentials",
    "externalAgents",
    "channelInstances",
    "channelLabels",
    "onboarding",
    "secondBrainPreset",
    "budget_policy",
    "companion_config",
    "backupSync",
    "securityDashboardSettings",
    "browserCloudProvider",
    "browserProxy",
    "captchaSolverConfig",
    "webFetchEscalation",
    "orgModelPolicy",
    "extensionClipAgent",
    "user_progression",
]

# ============================================================================
# Omni-Config: Domain-Specific Settings Models (Pre-flight Validation & Schema-Driven UI)
# ============================================================================

SearchServiceType = str


class SearchServiceConfigItem(BaseModel):
    """单条搜索服务配置"""

    id: str = Field(..., description="唯一标识符")
    name: str | None = Field(None, description="配置名称")
    enabled: bool = Field(default=False, description="是否启用")
    priority: int = Field(..., ge=1, le=5, description="优先级（1 最高，启用项内唯一）")
    search_service: SearchServiceType = Field(..., description="搜索服务提供商 slug")
    api_key: str | None = Field(None, description="API 密钥", json_schema_extra={"ui:widget": "password"})
    api_base: str | None = Field(None, description="自定义 API 基础地址")
    extra_params: dict[str, object] | None = Field(None, description="额外参数")
    latency: int | None = Field(None, description="延迟 (ms)")
    createdAt: int = Field(..., description="创建时间戳")

    @field_validator("search_service")
    @classmethod
    def validate_search_service_slug(cls, value: str) -> str:
        from app.core.integrations.search_catalog.registry import (
            SearchProviderCatalogRegistry,
        )

        registry = SearchProviderCatalogRegistry.get_instance()
        if not registry.is_known_slug(value):
            raise ValueError(f"Unknown search provider slug: {value}")
        return value

    @model_validator(mode="after")
    def validate_enabled_provider_ready(self) -> Self:
        if not self.enabled:
            return self
        from app.core.integrations.search_catalog.registry import (
            SearchProviderCatalogRegistry,
        )

        registry = SearchProviderCatalogRegistry.get_instance()
        if not registry.is_selectable_slug(self.search_service):
            raise ValueError(f"Search provider is not available: {self.search_service}")
        return self


class SearchServicesConfigValue(BaseModel):
    """搜索服务配置集合"""

    searchServiceConfigs: list[SearchServiceConfigItem] = Field(default_factory=list, description="搜索服务配置列表")

    @model_validator(mode="after")
    def validate_unique_enabled_priorities(self) -> Self:
        seen: set[int] = set()
        for item in self.searchServiceConfigs:
            if not item.enabled:
                continue
            if item.priority in seen:
                raise ValueError(f"Duplicate priority {item.priority} among enabled search configs")
            seen.add(item.priority)
        return self


class SecurityDashboardSettingsConfigValue(BaseModel):
    """GitHub repos monitored on the Security Center dashboard (Dependabot PR supplement)."""

    monitoredGithubRepos: list[str] = Field(
        default_factory=list,
        max_length=3,
        description="Up to 3 GitHub owner/repo slugs (e.g. org/app)",
    )


BrowserCloudProviderType = Literal["browserbase", "browserless", "notte", "custom"]

_PROVIDER_WS_TEMPLATES: dict[str, str] = {
    "browserbase": "wss://connect.browserbase.com?apiKey={credential}",
    "browserless": "wss://production-sfo.browserless.io?token={credential}",
    "notte": "wss://us-prod.notte.cc/sessions/connect?token={credential}",
}


class BrowserCloudProviderConfigValue(BaseModel):
    """Cloud browser provider configuration for remote browsing via Browserbase/Browserless/Notte."""

    enabled: bool = Field(default=False, description="Whether cloud browser is enabled")
    provider: BrowserCloudProviderType = Field(default="browserbase", description="Cloud browser provider")
    credential: str = Field(default="", description="API key or token for the provider")
    custom_ws_url: str = Field(
        default="",
        description="Custom WebSocket CDP URL (only used when provider='custom')",
    )

    def resolve_ws_endpoint(self) -> str | None:
        """Resolve the WebSocket endpoint URL from provider type and credential."""
        if not self.enabled or not self.credential:
            return None
        if self.provider == "custom":
            return self.custom_ws_url or None
        template = _PROVIDER_WS_TEMPLATES.get(self.provider)
        if template:
            return template.format(credential=self.credential)
        return None


class BrowserProxyConfigValue(BaseModel):
    """Browser proxy configuration for anti-detection browsing via residential/rotating proxies."""

    enabled: bool = Field(default=False, description="Whether browser proxy is enabled")
    proxies: list[str] = Field(
        default_factory=list,
        description="Proxy URL list (e.g. http://user:pass@host:port)",
    )


class CaptchaSolverConfigValue(BaseModel):
    """CAPTCHA auto-solver configuration for automated CAPTCHA resolution."""

    enabled: bool = Field(default=False, description="Whether auto CAPTCHA solving is enabled")
    api_key: str = Field(default="", description="CapSolver API key")


class WebFetchFirecrawlConfig(BaseModel):
    """Firecrawl settings for web fetch escalation."""

    inherit_from_search: bool = Field(
        default=True,
        alias="inheritFromSearch",
        description="Reuse enabled Firecrawl API key from searchServices when true",
    )
    api_key: str | None = Field(
        default=None,
        description="Dedicated Firecrawl API key override",
        json_schema_extra={"ui:widget": "password"},
    )
    api_base: str | None = Field(
        default=None,
        alias="apiBase",
        description="Custom Firecrawl API base URL for self-hosted instances",
    )
    network_isolation_confirmed: bool = Field(
        default=False,
        alias="networkIsolationConfirmed",
        description="Confirm custom self-hosted endpoint outbound network is isolated from internal/metadata networks",
    )

    class Config:
        populate_by_name = True


class WebFetchEscalationConfigValue(BaseModel):
    """Remote reader fallback (L4) after local HTTP fetch fails."""

    enabled: bool = Field(default=False, description="Enable remote fetch escalation (default OFF)")
    jina_api_key: str | None = Field(
        default=None,
        alias="jinaApiKey",
        description="Optional Jina Reader API key (null = free tier)",
        json_schema_extra={"ui:widget": "password"},
    )
    firecrawl: WebFetchFirecrawlConfig = Field(default_factory=WebFetchFirecrawlConfig)
    session_cap: int = Field(
        default=5,
        ge=1,
        le=50,
        alias="sessionCap",
        description="Max L4 attempts per agent session",
    )

    class Config:
        populate_by_name = True


OMNI_CONFIG_MODELS: dict[str, type[BaseModel]] = {
    "searchServices": SearchServicesConfigValue,
    "personalSettings": PersonalSettingsConfigValue,
    "securityDashboardSettings": SecurityDashboardSettingsConfigValue,
    "browserCloudProvider": BrowserCloudProviderConfigValue,
    "browserProxy": BrowserProxyConfigValue,
    "captchaSolverConfig": CaptchaSolverConfigValue,
    "webFetchEscalation": WebFetchEscalationConfigValue,
}

# ============================================================================
# Generic Config Models
# ============================================================================


class ConfigMeta(BaseModel):
    """配置元数据"""

    version: str = Field(..., description="版本号（时间戳_计数器格式）")
    updated_at: str = Field(..., alias="updatedAt", description="最后修改时间 (ISO 8601)")
    device_id: str = Field(..., alias="deviceId", description="最后修改的设备 ID")

    class Config:
        populate_by_name = True


class ConfigRecord(BaseModel):
    """配置记录"""

    key: str
    value: dict[str, object]
    version: str
    updated_at: str = Field(..., alias="updatedAt")
    device_id: str = Field(..., alias="deviceId")
    encrypted: bool = False
    is_system_default: bool = Field(default=False, alias="isSystemDefault")
    unreadable: bool = Field(default=False, description="Stored sealed but the key that opened it is gone; ``value`` is empty")

    class Config:
        populate_by_name = True


class ConfigSetRequest(BaseModel):
    """设置配置请求"""

    value: dict[str, object] = Field(..., description="配置值")
    expected_version: str | None = Field(None, alias="expectedVersion", description="期望的服务端版本（乐观锁）")
    device_id: str = Field(..., alias="deviceId", description="设备 ID")

    class Config:
        populate_by_name = True


class ConfigChange(BaseModel):
    """配置变更"""

    key: ConfigKey
    value: dict[str, object]
    expected_version: str | None = Field(
        None,
        alias="expectedVersion",
        description="期望的服务端版本（乐观锁），None 表示新配置",
    )
    timestamp: int

    class Config:
        populate_by_name = True


class ConfigSyncRequest(BaseModel):
    """批量同步请求"""

    changes: list[ConfigChange]
    device_id: str = Field(..., alias="deviceId")

    class Config:
        populate_by_name = True


class ConfigSyncResponse(BaseModel):
    """批量同步响应"""

    success: bool
    conflicts: list[ConfigKey] = Field(default_factory=list)
    new_versions: dict[str, str] = Field(default_factory=dict, alias="newVersions")
    error: str | None = None

    class Config:
        populate_by_name = True


class AllConfigsResponse(BaseModel):
    """获取所有配置响应"""

    configs: dict[str, ConfigRecord]


class ConflictErrorResponse(BaseModel):
    """版本冲突错误响应"""

    detail: str = "Version conflict"
    server_version: str = Field(..., alias="serverVersion")

    class Config:
        populate_by_name = True
