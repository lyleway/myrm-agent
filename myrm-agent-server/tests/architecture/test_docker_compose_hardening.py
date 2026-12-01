"""The local Docker stack keeps its container hardening.

[INPUT]
- docker-compose.yaml: the ``backend``, ``frontend`` and ``searxng`` services
- searxng/settings.yml: the SearXNG config the ``searxng`` service mounts
- app.services.agent.gateway::AgentGateway (POS: owns the in-flight turn drain budget used at shutdown)

[OUTPUT]
- Fails when the backend loses its privilege limits, its init process or a stop grace period that outlasts the turn
  drain, when the frontend loses capability dropping, the read-only root filesystem or the locked-down /tmp, or when
  SearXNG gets a committed secret key, a writable config mount or an entrypoint that no longer hands it a fresh key.

[POS]
tests/architecture/test_docker_compose_hardening.py - guard for the hardening of docker-compose.yaml. A container
that runs a model-driven agent keeps only the privileges it needs, and a stop signal never kills a turn that is
still draining; both are silent when removed, so they are pinned here. The SearXNG key is pinned by running the
entrypoint script itself: a key that is committed, or that the image falls back to, is shared by every install.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from app.services.agent.gateway import AgentGateway

_SERVER_ROOT = Path(__file__).resolve().parents[2]
_COMPOSE = _SERVER_ROOT / "docker-compose.yaml"
_SEARXNG_SETTINGS = _SERVER_ROOT / "searxng" / "settings.yml"
# The image's own entrypoint, which the compose entrypoint execs once the key is in the environment.
_SEARXNG_IMAGE_ENTRYPOINT = "/usr/local/searxng/entrypoint.sh"
_SEARXNG_KEY_PATTERN = re.compile(r"[A-Za-z0-9]{32,}")
# The steps after the drain (tunnel, watchers, database) need their own time before SIGKILL.
_SHUTDOWN_MARGIN_SECONDS = 30
_NO_NEW_PRIVILEGES = "no-new-privileges:true"
_BACKEND_DROPPED_CAPS = frozenset({"NET_RAW", "NET_ADMIN", "SYS_ADMIN", "MKNOD"})


def _service(name: str) -> dict[str, object]:
    raw = yaml.safe_load(_COMPOSE.read_text(encoding="utf-8"))
    service = raw["services"][name]
    assert isinstance(service, dict)
    return service


def _seconds(duration: object) -> int:
    """A Compose duration such as ``150s`` or ``2m30s`` in seconds."""
    assert isinstance(duration, str), f"stop_grace_period must be a duration string, got {duration!r}"
    units = {"h": 3600, "m": 60, "s": 1}
    parts = re.findall(r"(\d+)([hms])", duration)
    assert parts and "".join(f"{n}{u}" for n, u in parts) == duration, f"unparsable duration {duration!r}"
    return sum(int(n) * units[u] for n, u in parts)


def test_backend_drops_privileges_it_does_not_need() -> None:
    backend = _service("backend")
    assert _BACKEND_DROPPED_CAPS <= set(backend.get("cap_drop", []))
    assert _NO_NEW_PRIVILEGES in backend.get("security_opt", [])


def test_backend_runs_under_an_init_process() -> None:
    assert _service("backend").get("init") is True


def test_backend_stop_grace_outlasts_the_turn_drain() -> None:
    grace = _seconds(_service("backend").get("stop_grace_period"))
    drain = int(AgentGateway._DRAIN_TIMEOUT_DEFAULT)
    assert grace >= drain + _SHUTDOWN_MARGIN_SECONDS, (
        f"stop_grace_period {grace}s must exceed the {drain}s turn drain by {_SHUTDOWN_MARGIN_SECONDS}s, "
        "or Docker kills the backend while turns are still draining"
    )


def test_frontend_drops_all_capabilities_and_privilege_escalation() -> None:
    frontend = _service("frontend")
    assert frontend.get("cap_drop") == ["ALL"]
    assert _NO_NEW_PRIVILEGES in frontend.get("security_opt", [])


def test_frontend_root_filesystem_is_read_only_with_a_locked_down_tmp() -> None:
    frontend = _service("frontend")
    assert frontend.get("read_only") is True
    tmp_mounts = [str(mount) for mount in frontend.get("tmpfs", []) if str(mount).split(":", 1)[0] == "/tmp"]
    assert len(tmp_mounts) == 1, "the frontend needs exactly one tmpfs mount at /tmp"
    options = set(tmp_mounts[0].split(":", 1)[1].split(","))
    assert {"noexec", "nosuid"} <= options


_POSIX_SHELL = pytest.mark.skipif(sys.platform == "win32", reason="the searxng entrypoint is a POSIX shell script")


def _searxng_entrypoint_script() -> str:
    """The shell script of the ``searxng`` entrypoint, with Compose's ``$$`` escapes resolved."""
    entrypoint = _service("searxng").get("entrypoint")
    assert isinstance(entrypoint, list) and len(entrypoint) == 3 and entrypoint[:2] == ["/bin/sh", "-c"], (
        "the searxng entrypoint must be [/bin/sh, -c, <script>]"
    )
    script = entrypoint[2]
    assert isinstance(script, str) and script.rstrip().endswith(f"exec {_SEARXNG_IMAGE_ENTRYPOINT}"), (
        "the script must end by handing over to the image's own entrypoint"
    )
    return script.replace("$$", "$")


def _run_searxng_entrypoint(tmp_path: Path, *, path_prefix: str = "") -> subprocess.CompletedProcess[str]:
    """Run the entrypoint script with the image's entrypoint swapped for one that reports the key it was given."""
    reporter = tmp_path / "entrypoint.sh"
    reporter.write_text('#!/bin/sh\nprintf "%s" "$SEARXNG_SECRET"\n', encoding="utf-8")
    reporter.chmod(0o755)
    script = _searxng_entrypoint_script().replace(_SEARXNG_IMAGE_ENTRYPOINT, str(reporter))
    env = os.environ | ({"PATH": f"{path_prefix}{os.pathsep}{os.environ['PATH']}"} if path_prefix else {})
    return subprocess.run(["/bin/sh", "-c", script], capture_output=True, text=True, timeout=30, check=False, env=env)


def test_searxng_config_commits_no_secret_key() -> None:
    server = yaml.safe_load(_SEARXNG_SETTINGS.read_text(encoding="utf-8"))["server"]
    assert "secret_key" not in server, "a committed secret_key is shared by every install; the entrypoint derives one"


def test_searxng_config_is_mounted_read_only_and_never_rechowned() -> None:
    searxng = _service("searxng")
    config_mounts = [str(mount) for mount in searxng.get("volumes", []) if str(mount).split(":")[1:2] == ["/etc/searxng"]]
    assert len(config_mounts) == 1 and config_mounts[0].endswith(":ro"), "the tracked config must be mounted read-only"
    assert "FORCE_OWNERSHIP=false" in searxng.get("environment", []), "the image would chown the tracked directory"


@_POSIX_SHELL
def test_every_searxng_start_gets_its_own_key(tmp_path: Path) -> None:
    runs = [_run_searxng_entrypoint(tmp_path) for _ in range(2)]
    for run in runs:
        assert run.returncode == 0, run.stderr
        assert _SEARXNG_KEY_PATTERN.fullmatch(run.stdout), f"the key must be 32+ alphanumerics, got {len(run.stdout)} chars"
    assert runs[0].stdout != runs[1].stdout


@_POSIX_SHELL
def test_searxng_refuses_to_start_when_no_key_can_be_derived(tmp_path: Path) -> None:
    """SearXNG accepts an empty key as valid, so the script has to stop on its own."""
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    silent_head = fake_bin / "head"
    silent_head.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    silent_head.chmod(0o755)
    run = _run_searxng_entrypoint(tmp_path, path_prefix=str(fake_bin))
    assert run.returncode != 0 and run.stdout == "", "the image's entrypoint must not run without a key"
