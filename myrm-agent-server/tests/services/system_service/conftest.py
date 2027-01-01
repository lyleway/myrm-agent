"""Shared fixtures for system_service tests."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from app.services.system_service.identity import reset_identity_state_for_tests
from app.services.system_service.manager import ServiceContext


@pytest.fixture(autouse=True)
def _reset_service_identity() -> None:
    reset_identity_state_for_tests()
    yield
    reset_identity_state_for_tests()


def make_context(tmp_path: Path, platform: str = "macos") -> ServiceContext:
    project = tmp_path / "repo"
    script = project / "scripts" / "myrm"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text("#!/usr/bin/env bash\n", encoding="utf-8")
    dist = project / "myrm-agent-frontend" / "dist"
    dist.mkdir(parents=True, exist_ok=True)
    (dist / "index.html").write_text("<!doctype html>", encoding="utf-8")
    home = tmp_path / "home"
    home.mkdir()
    return ServiceContext(
        platform=platform,
        home=home,
        project_root=project,
        script_path=script,
        data_dir=tmp_path / "data",
        port=25808,
        user="tester",
        uid=501,
    )


def completed(args: list[str], returncode: int = 0, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args, returncode, stdout, stderr)


class FakeRunner:
    def __init__(self, responses: dict[tuple[str, ...], subprocess.CompletedProcess[str]] | None = None) -> None:
        self.calls: list[list[str]] = []
        self.responses = responses or {}
        self.launchctl_loaded = False

    def __call__(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        self.calls.append(args)
        if tuple(args) in self.responses:
            return self.responses[tuple(args)]
        if args[:2] == ["launchctl", "print"]:
            if not self.launchctl_loaded:
                return completed(args, 113, "", "Could not find service")
            return completed(args, 0, "state = running\n\tpid = 123\n")
        if args[:2] == ["launchctl", "bootstrap"]:
            self.launchctl_loaded = True
            return completed(args)
        if args[:2] == ["launchctl", "bootout"]:
            self.launchctl_loaded = False
            return completed(args)
        if args[:2] == ["systemctl", "--user"] and "is-active" in args:
            return completed(args, 0, "active\n")
        if args[:2] == ["systemctl", "--user"] and "show" in args:
            return completed(args, 0, "123\n")
        if args[0] == "loginctl":
            return completed(args, 0, "yes\n")
        return completed(args)
