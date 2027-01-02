"""Contracts of the user-level Myrm service and its host diagnosis.

[INPUT]
- (none: pure values and validation)

[OUTPUT]
- Constants for label/unit/identity file names and ports
- ServiceRecord: service identity published by the backend after it owns the locks and socket
- ServiceStatus / DoctorCheck / CheckStatus: CLI status and doctor items

[POS]
Neutral data contracts: no I/O and no OS commands, so units, identity and doctor share one vocabulary.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

SERVICE_LABEL = "com.myrm.agent"
SERVICE_UNIT = "myrm-agent"
SERVICE_KIND = "myrm-service"
SERVICE_SCHEMA = 1
SERVICE_OWNER_FILE = "service_owner.json"
DEFAULT_SERVICE_PORT = 25808
DEFAULT_SERVICE_HOST = "127.0.0.1"
DESKTOP_FRONTEND_PORT = 13000
EX_CONFIG = 78


class CheckStatus(StrEnum):
    OK = "ok"
    FAIL = "fail"
    SKIP = "skip"


@dataclass(frozen=True, slots=True)
class ServiceRecord:
    """Identity of the one backend that owns a data directory for the current boot and process lifetime."""

    schema: int
    kind: str
    pid: int
    boot: float
    started: float
    host: str
    port: int
    data_dir: str
    instance_id: str

    def as_dict(self) -> dict[str, object]:
        return {
            "schema": self.schema,
            "kind": self.kind,
            "pid": self.pid,
            "boot": self.boot,
            "started": self.started,
            "host": self.host,
            "port": self.port,
            "data_dir": self.data_dir,
            "instance_id": self.instance_id,
        }

    def identity_payload(self) -> dict[str, object]:
        """Fields the loopback-only health response returns to prove the server matches this record."""
        return {
            "instance_id": self.instance_id,
            "pid": self.pid,
            "boot": self.boot,
            "started": self.started,
        }

    @classmethod
    def from_dict(cls, raw: object) -> ServiceRecord | None:
        if not isinstance(raw, dict):
            return None
        schema = raw.get("schema")
        kind = raw.get("kind")
        pid = raw.get("pid")
        boot = raw.get("boot")
        started = raw.get("started")
        host = raw.get("host")
        port = raw.get("port")
        data_dir = raw.get("data_dir")
        instance_id = raw.get("instance_id")
        if isinstance(schema, bool) or not isinstance(schema, int) or schema != SERVICE_SCHEMA:
            return None
        if kind != SERVICE_KIND:
            return None
        if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
            return None
        if isinstance(boot, bool) or not isinstance(boot, (int, float)) or float(boot) <= 0:
            return None
        if isinstance(started, bool) or not isinstance(started, (int, float)) or float(started) <= 0:
            return None
        if not isinstance(host, str) or not host.strip():
            return None
        if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
            return None
        if not isinstance(data_dir, str) or not data_dir.strip():
            return None
        if not isinstance(instance_id, str) or not instance_id.strip():
            return None
        return cls(
            schema=schema,
            kind=kind,
            pid=pid,
            boot=float(boot),
            started=float(started),
            host=host,
            port=port,
            data_dir=data_dir,
            instance_id=instance_id,
        )


@dataclass(frozen=True, slots=True)
class ServiceStatus:
    platform: str
    installed: bool
    loaded: bool
    running: bool
    unit_path: str
    port: int
    data_dir: str
    pid: int | None
    identity_live: bool
    healthy: bool
    detail: str


@dataclass(frozen=True, slots=True)
class DoctorCheck:
    name: str
    status: CheckStatus
    detail: str
    fix: str | None = None
