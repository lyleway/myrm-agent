from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config.settings import settings
from app.core.infra.cors_validator import CORS_ORIGINS_DEFAULT, resolve_cors_origins
from app.middleware.auth import AuthMiddleware
from app.middleware.cache import CacheControlMiddleware
from app.middleware.e2ee import E2EEMiddleware
from app.middleware.host_allowlist import HostAllowlistMiddleware
from app.middleware.ingress import PublicIngressMiddleware
from app.middleware.max_body_size import MAX_REQUEST_BODY_BYTES, MaxBodySizeMiddleware
from app.middleware.observability import TracingMiddleware
from app.middleware.revocation_guard import RevocationGuardMiddleware
from app.middleware.session_idle import SessionIdleMiddleware
from app.middleware.text_sanitizer_middleware import TextSanitizerMiddleware
from app.middleware.webhook_security import RawBodyLimitMiddleware
from app.middleware.ws_auth import WsAuthMiddleware


def register_middlewares(app: FastAPI) -> None:
    """Register global middlewares."""
    # 中间件注册顺序（LIFO）：… → SessionIdle → Auth → E2EE → …
    # 实际执行顺序：… → E2EE → Auth → …（E2EE 必须先于 Auth 解密 pair/body）
    app.add_middleware(TextSanitizerMiddleware)
    app.add_middleware(HostAllowlistMiddleware)
    app.add_middleware(SessionIdleMiddleware)
    app.add_middleware(AuthMiddleware)
    app.add_middleware(E2EEMiddleware)
    app.add_middleware(WsAuthMiddleware)
    app.add_middleware(CacheControlMiddleware)
    app.add_middleware(RawBodyLimitMiddleware, max_size=1024 * 1024)
    app.add_middleware(MaxBodySizeMiddleware, max_size=MAX_REQUEST_BODY_BYTES)  # 全局请求体熔断器

    # CORS 最后注册，最先执行（处理 OPTIONS 预检）
    cors_origins = resolve_cors_origins(settings.cors_origins or CORS_ORIGINS_DEFAULT)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        max_age=600,
    )

    # Tracing: 为每个请求生成 trace_id，注入 ContextVar 供全链路日志关联
    app.add_middleware(TracingMiddleware)

    # Public Ingress Middleware 紧挨最外层注册：它在请求进入框架路由或 CORS 处理之前，修正反向代理丢失的 Host/Scheme
    app.add_middleware(PublicIngressMiddleware)

    # RevocationGuard 最后注册，在本函数注册的中间件里处于最外层：只包 send，凭据被撤销时断开该类已建立的 WebSocket 与事件流；
    # 其外只允许不碰 send 的尾斜杠别名（tests/architecture/test_credential_revocation_single_exit.py 固定登记点）
    app.add_middleware(RevocationGuardMiddleware)
