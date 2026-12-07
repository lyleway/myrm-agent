"""
[INPUT]
- app.services.webui.admin_store::admin_is_configured (POS: whether a WebUI admin exists)

[OUTPUT]
- entry_path: the frontend page that takes a one-time token as a link, for the credential state the instance is in now

[POS]
一次性令牌链接在前端上的落点：设置令牌的签发接口与启动横幅都从这里取路径，两处不会各拼各的。
"""

from __future__ import annotations

from app.services.webui.admin_store import admin_is_configured


def entry_path(token: str) -> str:
    """Path on the frontend that makes ``token`` a link; it is a link only once appended to the frontend's address.

    No admin yet: the setup page, the only page that can create one. An admin exists: the login page, which redeems the
    token for a session; the setup page would only refuse it and burn the token. The login page cannot take the setup
    page's place while no admin exists: it forwards a visitor to setup only when the host reports setup as not done, which
    a host in remote mode does and a local one does not, and redeeming a token without an admin is refused.
    """
    page = "login" if admin_is_configured() else "setup"
    return f"/auth/{page}?token={token}"
