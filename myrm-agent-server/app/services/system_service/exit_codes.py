"""Exit-code policy for the managed service entrypoint.

[INPUT]
- environment MYRM_SERVICE_LAUNCHD / MYRM_SERVICE_MODE (set by the generated user unit)

[OUTPUT]
- is_service_mode: whether this process runs as the managed user service
- permanent_exit_code: 78 (EX_CONFIG) for systemd, clean exit under launchd (which has no
  RestartPreventExitStatus and stops retrying a non-zero launchd job only via KeepAlive.SuccessfulExit=false)

[POS]
Shared by run.py, uvicorn_runner.py and the shell wrapper so permanent config/lock/port errors stop restart loops on
both platforms while transient crashes still exit non-zero and are restarted by the service manager.
"""

from __future__ import annotations

import os

from .models import EX_CONFIG


def is_service_mode() -> bool:
    return os.getenv("MYRM_SERVICE_MODE") == "1"


def permanent_exit_code() -> int:
    if os.getenv("MYRM_SERVICE_LAUNCHD") == "1":
        return 0
    return EX_CONFIG


__all__ = ["EX_CONFIG", "is_service_mode", "permanent_exit_code"]
