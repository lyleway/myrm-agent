"""FastAPI 应用程序入口

[INPUT]
app.api::api_router (POS: API 路由聚合)
app.server.lifespan::optimized_lifespan (POS: 生命周期函数)
app.config.settings::settings (POS: 统一配置中心)
app.core.monitoring::FASTAPI_TELEMETRY (POS: FastAPI 原生遥测策略：不产出 HTTP 请求 span，不自建导出器)
app.startup.listen_address::publish_listen_address (POS: 以脚本运行时解析监听地址并上报给 /api/v1/health)

[OUTPUT]
FastAPI 应用实例：HTTP 服务入口，生命周期管理，中间件注册，Prometheus metrics暴露，
OpenAPI schema（含 bearerAuth security scheme 和 API 认证说明）

[POS]
应用入口。创建 FastAPI 实例，注册路由和中间件，管理启动/关闭生命周期。
支持三种运行模式（Desktop/WebUI Local/WebUI Remote），根据环境变量动态配置监听地址和端口。
通过 _custom_openapi() 注入 bearerAuth security scheme，使 Swagger UI Authorize 按钮可用。
`/health` 先于全部 include_router 注册：FastAPI 按注册顺序匹配，并在首次匹配时构建途经的每个 router 的路由状态，
`/health` 排在最后会让第一次健康探测就构建整张路由表（见 app/api/router.py 的首屏路由段）。
脚本入口（桌面 sidecar 的 PyInstaller 入口）以 `log_config=None` 启动 uvicorn，与 app/startup/uvicorn_runner.py 一致：
uvicorn 的日志器沿用 configure_logging() 装的根处理器，请求行与异常回溯同样脱敏。
"""

from __future__ import annotations

import logging

from fastapi import FastAPI

from app.api.apps.manifest import router as apps_manifest_router
from app.api.channels.channel_ingress import router as channel_ingress_router
from app.api.internal.agent_audit import router as internal_agent_audit_router
from app.api.internal.agent_interrupt import router as internal_agent_interrupt_router
from app.api.internal.background_shell_status import (
    router as internal_background_shell_status_router,
)
from app.api.internal.org_policy_sync.org_managed_approval_policy_sync import (
    router as internal_org_managed_approval_policy_sync_router,
)
from app.api.internal.org_policy_sync.org_mcp_sync import (
    router as internal_org_mcp_sync_router,
)
from app.api.internal.org_policy_sync.org_model_policy_sync import (
    frontend_router as org_model_policy_frontend_router,
)
from app.api.internal.org_policy_sync.org_model_policy_sync import (
    router as internal_org_model_policy_sync_router,
)
from app.api.internal.skills_killswitch import (
    router as internal_skills_killswitch_router,
)
from app.api.mem0_compat.router import mem0_compat_router
from app.api.openai_compat.router import openai_compat_router
from app.api.router import api_router
from app.api.webui.router import router as webui_router
from app.config.logging import configure_logging
from app.config.settings import settings
from app.core.monitoring import FASTAPI_TELEMETRY
from app.core.security.integration_write_patterns import (
    register_server_integration_write_patterns,
)
from app.core.security.third_party_visible_tools import (
    register_server_third_party_visible_tools,
)
from app.core.utils.errors import register_exception_handlers
from app.database.operations.db_operational_handlers import (
    register_database_operational_handlers,
)
from app.middleware.trailing_slash_alias import register_trailing_slash_aliases
from app.server.exceptions import general_exception_handler, not_found_handler
from app.server.lifespan import optimized_lifespan
from app.server.middlewares import register_middlewares
from app.server.openapi_security import OPENAPI_API_DESCRIPTION, install_custom_openapi
from app.server.spa_static import register_spa_static

logger = logging.getLogger(__name__)

configure_logging()
register_server_integration_write_patterns()
register_server_third_party_visible_tools()

app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description=OPENAPI_API_DESCRIPTION,
    lifespan=optimized_lifespan,
    telemetry=FASTAPI_TELEMETRY,
)

install_custom_openapi(app)

register_middlewares(app)


# Registered before every router: FastAPI matches in registration order and builds the route state of each router a
# request has to walk past, so a /health registered last would make the first poll build the whole table.
@app.get("/health")
async def health_check() -> str:
    return "ok"


app.include_router(api_router, prefix=settings.api_prefix)
app.include_router(channel_ingress_router, prefix="/api")
app.include_router(internal_agent_interrupt_router, prefix="/api")
app.include_router(internal_agent_audit_router)
app.include_router(internal_background_shell_status_router)
app.include_router(internal_org_mcp_sync_router)
app.include_router(internal_org_model_policy_sync_router)
app.include_router(internal_org_managed_approval_policy_sync_router)
app.include_router(org_model_policy_frontend_router, prefix=settings.api_prefix)
app.include_router(internal_skills_killswitch_router)
app.include_router(openai_compat_router)
app.include_router(mem0_compat_router)
app.include_router(webui_router)
app.include_router(apps_manifest_router)

register_database_operational_handlers(app)
register_exception_handlers(app)
app.add_exception_handler(404, not_found_handler)
app.add_exception_handler(Exception, general_exception_handler)
# 必须在全部 include_router 之后：以已注册路由表为准，为以斜杠结尾的集合端点补齐「去斜杠」别名，
# 避免经 Next 代理（尾斜杠被吃掉）后触发跨源 307，导致桌面端会话/项目列表加载失败。
register_trailing_slash_aliases(app)
register_spa_static(app)


if __name__ == "__main__":
    import uvicorn

    from app.startup.listen_address import publish_listen_address

    host, port = publish_listen_address()
    # log_config=None：uvicorn 的日志器沿用 configure_logging() 装的根处理器（脱敏、级别），不另装私有处理器。
    uvicorn.run(app, host=host, port=port, log_config=None)
