"""
[INPUT]
- app.config.settings::settings.database.state_dir (POS: workspace root)

[OUTPUT]
- SetupToken: a setup token with its expiry and the credential generation it was issued under
- save_pending_setup_token / load_pending_setup_token / clear_pending_setup_token

[POS]
持久化未消费的 WebUI setup token 及其签发时的凭据代际：进程重启不丢首次配置链路，也不让已失效的令牌复活。文件只有一个槽位，存最近签发的一枚。
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from app.config.settings import settings

logger = logging.getLogger(__name__)

_PENDING_RELATIVE = Path("webui") / "pending_setup.json"


@dataclass(frozen=True, slots=True)
class SetupToken:
    """A one-time setup token; ``generation`` is the credential state it was issued under (None: no admin yet)."""

    token: str
    expires_at: float
    generation: str | None


def _pending_path() -> Path:
    return Path(settings.database.state_dir) / _PENDING_RELATIVE


def save_pending_setup_token(setup_token: SetupToken) -> None:
    path = _pending_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(setup_token), indent=2), encoding="utf-8")
    path.chmod(0o600)


def load_pending_setup_token() -> SetupToken | None:
    path = _pending_path()
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:  # ValueError: broken JSON and bytes that are not UTF-8
        logger.warning("Failed to read pending setup token: %s", exc)
        return None
    # Valid JSON of another shape is as unusable as broken JSON; this runs while the token service is built at import.
    if not isinstance(raw, dict):
        return None
    token = raw.get("token")
    expires_at = raw.get("expires_at")
    generation = raw.get("generation")
    if not isinstance(token, str) or not isinstance(expires_at, (int, float)):
        return None
    # A token whose generation was never recorded cannot be tied to any credential state, so it is not restored.
    if "generation" not in raw or not (generation is None or isinstance(generation, str)):
        return None
    if float(expires_at) <= time.time():
        clear_pending_setup_token()
        return None
    return SetupToken(token=token, expires_at=float(expires_at), generation=generation)


def clear_pending_setup_token() -> None:
    path = _pending_path()
    if path.is_file():
        path.unlink(missing_ok=True)


__all__ = [
    "SetupToken",
    "clear_pending_setup_token",
    "load_pending_setup_token",
    "save_pending_setup_token",
]
