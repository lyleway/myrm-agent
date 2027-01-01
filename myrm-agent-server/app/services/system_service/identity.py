"""Service identity file under the data directory.

[INPUT]
- app.services.system_service.models::{ServiceRecord, SERVICE_* constants}
- psutil (POS: boot time and process creation time for PID-reuse-safe validation)

[OUTPUT]
- resolve_data_dir / service_owner_path / read_service_record
- publish_service_identity: written by the backend only after locks and bind succeed
- clear_service_identity: same-generation cleanup; never removes another instance's record
- record_is_live: whether the recorded pid/boot/started triple still describes the running process
- current_service_identity_summary: loopback-only health payload of the current process

[POS]
The record is discovery plus identity evidence, never authorization: the desktop must cross-check it against the
live server's health payload before connecting, and the server itself owns writing and same-generation cleanup.
"""

from __future__ import annotations

import json
import os
import threading
import uuid
from pathlib import Path

import psutil
from myrm_agent_harness.api import resolve_data_dir as resolve_harness_data_dir

from .models import (
    DEFAULT_SERVICE_HOST,
    SERVICE_KIND,
    SERVICE_OWNER_FILE,
    SERVICE_SCHEMA,
    ServiceRecord,
)

_publish_lock = threading.Lock()
_published_record: ServiceRecord | None = None
_BOOT_TOLERANCE_SECONDS = 2.0
_STARTED_TOLERANCE_SECONDS = 5.0


def resolve_data_dir(raw: str | None = None) -> Path:
    """Resolve the state root: explicit CLI override, else the harness SSOT resolver (MYRM_DATA_DIR/default)."""
    candidate = raw.strip() if isinstance(raw, str) and raw.strip() else ""
    if candidate:
        return Path(candidate).expanduser().resolve()
    return Path(resolve_harness_data_dir()).expanduser().resolve()


def service_owner_path(data_dir: Path) -> Path:
    return data_dir / SERVICE_OWNER_FILE


def read_service_record(data_dir: Path) -> ServiceRecord | None:
    try:
        raw = json.loads(service_owner_path(data_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return ServiceRecord.from_dict(raw)


def _write_record_atomic(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, indent=2))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def publish_service_identity(
    *,
    data_dir: Path,
    host: str = DEFAULT_SERVICE_HOST,
    port: int,
) -> ServiceRecord:
    """Publish this process's identity after locks and socket bind have both succeeded."""
    resolved = Path(data_dir).expanduser().resolve()
    process = psutil.Process(os.getpid())
    record = ServiceRecord(
        schema=SERVICE_SCHEMA,
        kind=SERVICE_KIND,
        pid=os.getpid(),
        boot=round(psutil.boot_time(), 3),
        started=round(process.create_time(), 3),
        host=host,
        port=port,
        data_dir=str(resolved),
        instance_id=uuid.uuid4().hex,
    )
    _write_record_atomic(service_owner_path(resolved), record.as_dict())
    with _publish_lock:
        global _published_record
        _published_record = record
    return record


def clear_service_identity(instance_id: str, *, data_dir: Path) -> bool:
    """Remove the identity only when it still belongs to this generation."""
    removed = False
    path = service_owner_path(data_dir)
    current = read_service_record(data_dir)
    if current is not None and current.instance_id == instance_id:
        try:
            path.unlink(missing_ok=True)
            removed = True
        except OSError:
            removed = False
    with _publish_lock:
        global _published_record
        if _published_record is not None and _published_record.instance_id == instance_id:
            _published_record = None
    return removed


def record_is_live(record: ServiceRecord | None) -> bool:
    if record is None:
        return False
    try:
        if not psutil.pid_exists(record.pid):
            return False
        process = psutil.Process(record.pid)
        if process.status() == psutil.STATUS_ZOMBIE:
            return False
        if abs(psutil.boot_time() - record.boot) > _BOOT_TOLERANCE_SECONDS:
            return False
        if abs(process.create_time() - record.started) > _STARTED_TOLERANCE_SECONDS:
            return False
    except (psutil.Error, OSError, ValueError):
        return False
    return True


def current_service_identity_summary() -> dict[str, object] | None:
    with _publish_lock:
        if _published_record is None:
            return None
        return _published_record.identity_payload()


def reset_identity_state_for_tests() -> None:
    with _publish_lock:
        global _published_record
        _published_record = None


__all__ = [
    "clear_service_identity",
    "current_service_identity_summary",
    "publish_service_identity",
    "read_service_record",
    "record_is_live",
    "reset_identity_state_for_tests",
    "resolve_data_dir",
    "service_owner_path",
]
