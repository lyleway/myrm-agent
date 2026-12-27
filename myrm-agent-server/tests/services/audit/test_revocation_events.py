"""Revocation reporting: one INFO line per revocation, an audit event only where the deployment audits auth, never key material."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.security.auth.connection_registry import CredentialClass
from app.services.audit.revocation_events import report_revocation


@pytest.fixture
def audit_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "logs" / "auth_audit.jsonl"
    monkeypatch.setattr("app.middleware.auth_audit.AUDIT_LOG_FILE", path)
    return path


def _audit(monkeypatch: pytest.MonkeyPatch, *, enabled: bool) -> None:
    monkeypatch.setattr(
        "app.services.audit.revocation_events.get_deployment_capabilities",
        lambda: SimpleNamespace(enables_auth_audit=enabled),
    )


def _events(path: Path) -> list[dict[str, object]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_local_deployments_log_one_info_line_and_keep_no_audit_file(
    audit_file: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _audit(monkeypatch, enabled=False)

    with caplog.at_level(logging.INFO, logger="app.services.audit.revocation_events"):
        report_revocation("change_password", client="10.0.0.1", classes={CredentialClass.PAIR, CredentialClass.BROWSER}, closed=3)

    [record] = caplog.records
    assert record.levelno == logging.INFO
    assert record.getMessage() == "Credentials revoked: reason=change_password classes=browser,pair closed=3 client=10.0.0.1"
    assert not audit_file.exists()


def test_audited_deployments_also_record_a_session_revoked_event_with_the_classes_and_the_count(
    audit_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _audit(monkeypatch, enabled=True)

    report_revocation("protection_enabled", client="10.0.0.1", classes=frozenset(CredentialClass), closed=4)

    [event] = _events(audit_file)
    assert event["type"] == "session_revoked"
    assert event["ip"] == "10.0.0.1"
    assert event["meta"] == {"reason": "protection_enabled", "classes": ["browser", "open_network", "pair"], "closed": 4}
