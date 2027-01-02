"""
[INPUT]
- app.services.webui.admin_store (POS: admin credential persistence)
- app.services.webui.access_policy (POS: WebUI 访问策略，供 identity 与 auth_service 共用，避免循环依赖)
- app.services.webui.passwords (POS: scrypt password hashing and verification for the WebUI admin)
- app.services.webui.protection_store (POS: WebUI 访问密码保护开关)
- app.services.webui.temp_token (POS: setup token issuance, tokens bound to the credential generation)
- app.services.webui.session (POS: signed session cookies)
- app.remote_access.pairing (POS: mobile pair token HMAC signing)
- app.config.deploy_mode (POS: local vs remote WebUI flags)
- app.core.security.auth.identity (POS: shared request identity resolution for HTTP and WebSocket scopes)
- app.core.security.auth.failed_attempt_guard (POS: one failure budget for every admin-password check)
- app.core.security.auth.connection_registry (POS: credential classes and the live connections a revocation closes)
- app.core.web_push.native_push (POS: native push device registrations a revocation cascades through)
- app.services.audit.lockout_events (POS: lockout log/audit report)
- app.services.audit.revocation_events (POS: revocation log/audit report)

[OUTPUT]
- WebuiAuthService: resolve_status, setup_admin, login, exchange_temp_token, verify_admin_password, change_password, disable_password_protection, update_protection_enabled, generate_setup_token, attach_session_cookie, clear_session_cookie
- WebuiAuthStatus: what resolve_status answers
- AdminPasswordLockedError: raised while a client is locked out of the admin-password budget
- webui_auth_service: process singleton

[POS]
WebUI 浏览器会话认证编排（本地/远程单机，非控制平面 Sandbox 登录）。
Credentials are revoked through exactly one exit, ``_revoke_credentials``: change-password revokes the browser and pair
classes, turning protection on revokes all three classes, turning it off revokes nothing. The exit rotates the keys,
then closes the live connections of the revoked classes, then writes the audit record, so a revocation never stops at
"the next request is refused" while open sockets and streams keep going.
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import Request, Response

from app.config.deploy_mode import DeployMode, get_deploy_mode, is_webui_remote_mode
from app.core.security.auth.connection_registry import CredentialClass, connection_registry
from app.core.security.auth.failed_attempt_guard import FailedAttemptGuard
from app.core.security.auth.identity import is_loopback_ip
from app.core.web_push.native_push import get_mobile_push_device_service
from app.remote_access.pairing import rotate_pairing_key
from app.services.audit.lockout_events import report_lockout
from app.services.audit.revocation_events import RevocationReason, report_revocation
from app.services.webui.access_policy import local_api_requires_session
from app.services.webui.admin_store import WebuiAdminRecord, admin_is_configured, load_admin, save_admin
from app.services.webui.passwords import hash_password, verify_password
from app.services.webui.protection_store import (
    set_password_protection_enabled,
)
from app.services.webui.session import (
    SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    create_session_value,
    parse_session_value,
    rotate_session_signing_key,
)
from app.services.webui.temp_token import temp_token_service

_LOCAL_USER_ID = "local-user"

# Changing the password signs out every browser session and every paired phone (both verify against keys that rotate).
_PASSWORD_CHANGE_CLASSES = frozenset({CredentialClass.BROWSER, CredentialClass.PAIR})
# Turning protection on also ends what was admitted while nobody had to sign in (LAN and tailnet sources without a password).
_PROTECTION_ENABLED_CLASSES = frozenset(CredentialClass)


class AdminPasswordLockedError(PermissionError):
    """The client used up its failure budget for admin-password checks and is locked out for ``retry_after`` seconds."""

    def __init__(self, retry_after: int) -> None:
        super().__init__(f"Too many failed attempts. Retry after {retry_after} seconds.")
        self.retry_after = retry_after


@dataclass(frozen=True, slots=True)
class WebuiAuthStatus:
    is_setup_done: bool
    is_authenticated: bool
    user_id: str
    username: str
    role: str


class WebuiAuthService:
    def __init__(self) -> None:
        self._login_guard = FailedAttemptGuard()

    @staticmethod
    def _client_key(request: Request) -> str:
        return request.client.host if request.client else "unknown"

    def _session_username(self, request: Request) -> str | None:
        cookie = request.cookies.get(SESSION_COOKIE_NAME)
        return parse_session_value(cookie)

    def _password_required(self) -> bool:
        return local_api_requires_session()

    def resolve_status(self, request: Request) -> WebuiAuthStatus:
        if get_deploy_mode() == DeployMode.SANDBOX:
            return WebuiAuthStatus(
                is_setup_done=True,
                is_authenticated=True,
                user_id=_LOCAL_USER_ID,
                username="Local User",
                role="admin",
            )

        configured = admin_is_configured()
        remote = is_webui_remote_mode()
        client_ip = request.client.host if request.client else ""
        loopback = is_loopback_ip(client_ip)

        if not configured:
            if remote:
                return WebuiAuthStatus(
                    is_setup_done=False,
                    is_authenticated=False,
                    user_id=_LOCAL_USER_ID,
                    username="admin",
                    role="admin",
                )
            return WebuiAuthStatus(
                is_setup_done=True,
                is_authenticated=True,
                user_id=_LOCAL_USER_ID,
                username="Local User",
                role="admin",
            )

        admin = load_admin()
        display_name = admin.username if admin else "admin"
        session_user = self._session_username(request)
        if session_user:
            return WebuiAuthStatus(
                is_setup_done=True,
                is_authenticated=True,
                user_id=_LOCAL_USER_ID,
                username=session_user,
                role="admin",
            )
        if loopback and (not self._password_required() or not remote):
            return WebuiAuthStatus(
                is_setup_done=True,
                is_authenticated=True,
                user_id=_LOCAL_USER_ID,
                username=display_name,
                role="admin",
            )
        return WebuiAuthStatus(
            is_setup_done=True,
            is_authenticated=False,
            user_id=_LOCAL_USER_ID,
            username=display_name,
            role="admin",
        )

    @staticmethod
    def _request_uses_https(request: Request) -> bool:
        if request.url.scheme == "https":
            return True
        forwarded = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
        return forwarded == "https"

    def attach_session_cookie(self, response: Response, username: str, *, request: Request | None = None) -> None:
        value = create_session_value(username)
        secure = self._request_uses_https(request) if request is not None else False
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=value,
            max_age=SESSION_TTL_SECONDS,
            httponly=True,
            samesite="lax",
            secure=secure,
            path="/",
        )

    async def _revoke_credentials(self, request: Request, classes: frozenset[CredentialClass], reason: RevocationReason) -> None:
        """The one exit through which credentials are revoked.

        The order is fixed: rotate the keys first, so nothing that arrives afterwards verifies against the old ones;
        then close the live connections of the revoked classes, so nothing admitted before survives; record it last,
        with the number of connections that were closed.
        """
        if CredentialClass.BROWSER in classes:
            rotate_session_signing_key()
        if CredentialClass.PAIR in classes:
            rotate_pairing_key()
        closed = await connection_registry.revoke(classes)
        await get_mobile_push_device_service().remove_by_credential_class(classes)
        report_revocation(reason, client=self._client_key(request), classes=classes, closed=closed)

    def clear_session_cookie(self, response: Response) -> None:
        response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")

    def setup_admin(
        self,
        request: Request,
        *,
        temp_token: str,
        username: str,
        password: str,
    ) -> None:
        if not temp_token_service.consume_token(temp_token):
            raise ValueError("Invalid or expired setup token")
        if admin_is_configured():
            raise ValueError("Admin account is already configured")
        cleaned = username.strip()
        if not cleaned:
            raise ValueError("Username is required")
        if len(password) < 8:
            raise ValueError("Password must be at least 8 characters")
        save_admin(cleaned, hash_password(password))

    def verify_admin_password(
        self,
        request: Request,
        admin: WebuiAdminRecord,
        password: str,
        *,
        username: str | None = None,
    ) -> bool:
        """Check *password* (and *username*, when given) against the single admin credential.

        Login, change-password and disable-protection verify the same secret, so they spend one failure budget per
        client: a locked client is refused before any hash is computed, a mismatch is counted, a match clears the count.
        """
        client = self._client_key(request)
        retry_after = self._login_guard.retry_after(client)
        if retry_after is not None:
            raise AdminPasswordLockedError(retry_after)

        username_matches = username is None or username.strip() == admin.username
        matches = username_matches and verify_password(password, admin.password_hash)
        if matches:
            self._login_guard.clear(client)
        elif self._login_guard.record_failure(client):
            report_lockout("webui_login", client=client)
        return matches

    def login(
        self,
        request: Request,
        *,
        username: str,
        password: str,
    ) -> str:
        if not self._password_required() and not admin_is_configured():
            self._login_guard.clear(self._client_key(request))
            return "Local User"

        admin = load_admin()
        if admin is None:
            raise ValueError("Admin account is not configured")

        if not self.verify_admin_password(request, admin, password, username=username):
            raise ValueError("Invalid username or password")
        return admin.username

    def exchange_temp_token(self, request: Request, *, temp_token: str) -> str:
        if not admin_is_configured():
            raise ValueError("Admin account is not configured")
        if not temp_token_service.consume_token(temp_token):
            raise ValueError("Invalid or expired token")
        admin = load_admin()
        if admin is None:
            raise ValueError("Admin account is not configured")
        self._login_guard.clear(self._client_key(request))
        return admin.username

    async def change_password(
        self,
        request: Request,
        *,
        current_password: str,
        new_password: str,
    ) -> str:
        admin = load_admin()
        if admin is None:
            raise ValueError("Admin account is not configured")
        if not self.verify_admin_password(request, admin, current_password):
            raise ValueError("Invalid current password")
        if len(new_password) < 8:
            raise ValueError("Password must be at least 8 characters")
        save_admin(admin.username, hash_password(new_password))
        await self._revoke_credentials(request, _PASSWORD_CHANGE_CLASSES, "change_password")
        return admin.username

    def disable_password_protection(self, request: Request, *, password: str) -> None:
        admin = load_admin()
        if admin is None:
            set_password_protection_enabled(False)
            return
        if not self.verify_admin_password(request, admin, password):
            raise ValueError("Invalid password")
        set_password_protection_enabled(False)

    async def update_protection_enabled(self, request: Request, *, enabled: bool) -> None:
        set_password_protection_enabled(enabled)
        if enabled:
            await self._revoke_credentials(request, _PROTECTION_ENABLED_CLASSES, "protection_enabled")

    def generate_setup_token(self, request: Request) -> str:
        if not admin_is_configured():
            client_ip = request.client.host if request.client else ""
            if not is_loopback_ip(client_ip):
                raise PermissionError("Setup token can only be generated from loopback before admin exists")
            return temp_token_service.generate_token()
        status = self.resolve_status(request)
        if not status.is_authenticated:
            raise PermissionError("Authentication required to generate setup token")
        return temp_token_service.generate_token()


webui_auth_service = WebuiAuthService()


__all__ = ["AdminPasswordLockedError", "WebuiAuthStatus", "WebuiAuthService", "webui_auth_service"]
