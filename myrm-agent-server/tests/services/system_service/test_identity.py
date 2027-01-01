"""Service identity publication, validation and same-generation cleanup."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import psutil

from app.services.system_service.identity import (
    clear_service_identity,
    current_service_identity_summary,
    publish_service_identity,
    read_service_record,
    record_is_live,
    resolve_data_dir,
)
from app.services.system_service.models import SERVICE_KIND, SERVICE_OWNER_FILE, SERVICE_SCHEMA, ServiceRecord


def test_publish_read_and_same_generation_cleanup(tmp_path: Path) -> None:
    record = publish_service_identity(data_dir=tmp_path, host="127.0.0.1", port=25808)

    stored = read_service_record(tmp_path)
    assert stored == record
    assert record.pid == os.getpid()
    assert record.kind == SERVICE_KIND
    assert record.schema == SERVICE_SCHEMA
    assert record.data_dir == str(tmp_path.resolve())
    assert record_is_live(record) is True
    assert current_service_identity_summary() == record.identity_payload()
    path = tmp_path / SERVICE_OWNER_FILE
    assert stat.S_IMODE(path.stat().st_mode) == 0o600

    assert clear_service_identity("other-generation", data_dir=tmp_path) is False
    assert path.is_file()
    assert clear_service_identity(record.instance_id, data_dir=tmp_path) is True
    assert not path.exists()
    assert current_service_identity_summary() is None


def test_publish_overwrites_previous_record_atomically(tmp_path: Path) -> None:
    first = publish_service_identity(data_dir=tmp_path, host="127.0.0.1", port=25808)
    second = publish_service_identity(data_dir=tmp_path, host="127.0.0.1", port=25809)

    assert second.instance_id != first.instance_id
    assert read_service_record(tmp_path) == second
    assert clear_service_identity(first.instance_id, data_dir=tmp_path) is False
    assert read_service_record(tmp_path) == second


def test_malformed_and_stale_records_are_rejected() -> None:
    assert ServiceRecord.from_dict(None) is None
    assert ServiceRecord.from_dict({"schema": 2, "kind": SERVICE_KIND}) is None
    valid = ServiceRecord(
        schema=SERVICE_SCHEMA,
        kind=SERVICE_KIND,
        pid=os.getpid(),
        boot=psutil.boot_time(),
        started=psutil.Process(os.getpid()).create_time(),
        host="127.0.0.1",
        port=25808,
        data_dir="/tmp/data",
        instance_id="abc",
    )
    assert ServiceRecord.from_dict({**valid.as_dict(), "pid": True}) is None
    assert ServiceRecord.from_dict({**valid.as_dict(), "boot": True}) is None
    assert ServiceRecord.from_dict({**valid.as_dict(), "port": 70000}) is None
    assert ServiceRecord.from_dict({**valid.as_dict(), "instance_id": ""}) is None
    assert record_is_live(None) is False
    assert record_is_live(ServiceRecord(**{**valid.as_dict(), "pid": 999_999_999})) is False
    assert record_is_live(ServiceRecord(**{**valid.as_dict(), "boot": psutil.boot_time() - 100})) is False
    assert record_is_live(ServiceRecord(**{**valid.as_dict(), "started": psutil.Process(os.getpid()).create_time() - 100})) is False


def test_resolve_data_dir_prefers_explicit_then_env(monkeypatch, tmp_path: Path) -> None:
    env_dir = tmp_path / "env-data"
    explicit_dir = tmp_path / "explicit-data"
    monkeypatch.setenv("MYRM_DATA_DIR", str(env_dir))
    assert resolve_data_dir() == env_dir.resolve()
    assert resolve_data_dir(str(explicit_dir)) == explicit_dir.resolve()
    monkeypatch.delenv("MYRM_DATA_DIR", raising=False)
    assert resolve_data_dir() == Path("~/.myrm").expanduser().resolve()
