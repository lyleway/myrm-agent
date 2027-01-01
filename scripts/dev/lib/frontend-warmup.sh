#!/usr/bin/env bash
# Frontend compile warmth gate — SSOT for "GET / is hot" (not just port LISTEN or one-off HTTP 200).
# Sourced by dev-stack.sh; do not execute directly.
set -euo pipefail

_MYRM_WARMUP_LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if ! declare -f myrm_chrome_e2e_launch_background >/dev/null 2>&1; then
  # shellcheck source=../myrm-chrome-e2e-lib.sh
  source "${_MYRM_WARMUP_LIB_DIR}/../myrm-chrome-e2e-lib.sh"
fi

# shellcheck source=frontend-client-warmup.sh
source "${_MYRM_WARMUP_LIB_DIR}/frontend-client-warmup.sh"

FRONTEND_WARM_STREAK="${MYRM_FRONTEND_WARM_STREAK:-2}"
FRONTEND_WARM_MAX_SEC="${MYRM_FRONTEND_WARM_MAX_SEC:-180}"
FRONTEND_WARM_FAST_SEC="${MYRM_FRONTEND_WARM_FAST_SEC:-2}"
MYRM_UI_HEAL_SLOW_SEC="${MYRM_UI_HEAL_SLOW_SEC:-5}"
MYRM_UI_HEAL_PROBE_TIMEOUT_SEC="${MYRM_UI_HEAL_PROBE_TIMEOUT_SEC:-}"

_attach_ui_probe_timeout_sec() {
  if [[ "${MYRM_UI_HEAL_PROBE_TIMEOUT_SEC:-}" =~ ^[0-9]+$ && "${MYRM_UI_HEAL_PROBE_TIMEOUT_SEC}" -gt 0 ]]; then
    echo "${MYRM_UI_HEAL_PROBE_TIMEOUT_SEC}"
    return 0
  fi
  local resolved=""
  resolved="$("${PREFLIGHT_PY:-python3}" -c "
import sys
sys.path.insert(0, '${_MYRM_WARMUP_LIB_DIR}')
from dev_gate.contract import attach_ui_probe_timeout_sec
print(int(attach_ui_probe_timeout_sec()))
" 2>/dev/null)" || true
  if [[ "${resolved}" =~ ^[0-9]+$ && "${resolved}" -gt 0 ]]; then
    echo "${resolved}"
    return 0
  fi
  echo 12
}

# A probe that fails decides to restart the shared frontend, so its budget must follow the same
# host-load SSOT as the contract instead of a fixed 8s that a busy host blows through.
_attach_ui_stale_probe_timeout_sec() {
  if [[ "${MYRM_E2E_ATTACH_UI_STALE_PROBE_TIMEOUT_SEC:-}" =~ ^[0-9]+$ && "${MYRM_E2E_ATTACH_UI_STALE_PROBE_TIMEOUT_SEC}" -gt 0 ]]; then
    echo "${MYRM_E2E_ATTACH_UI_STALE_PROBE_TIMEOUT_SEC}"
    return 0
  fi
  local resolved=""
  resolved="$("${PREFLIGHT_PY:-python3}" -c "
import sys
sys.path.insert(0, '${_MYRM_WARMUP_LIB_DIR}')
from dev_gate.contract import attach_ui_stale_probe_timeout_sec
print(int(attach_ui_stale_probe_timeout_sec()))
" 2>/dev/null)" || true
  if [[ "${resolved}" =~ ^[0-9]+$ && "${resolved}" -gt 0 ]]; then
    echo "${resolved}"
    return 0
  fi
  echo 8
}

# The slow band and its probe come from one contract function pair, so the band can never
# demand an answer faster than the probe that measures it.
_attach_ui_stale_slow_sec() {
  local resolved=""
  resolved="$("${PREFLIGHT_PY:-python3}" -c "
import sys
sys.path.insert(0, '${_MYRM_WARMUP_LIB_DIR}')
from dev_gate.contract import attach_ui_stale_slow_sec
print(int(attach_ui_stale_slow_sec()))
" 2>/dev/null)" || true
  if [[ "${resolved}" =~ ^[0-9]+$ && "${resolved}" -gt 0 ]]; then
    echo "${resolved}"
    return 0
  fi
  echo "${MYRM_UI_HEAL_SLOW_SEC:-5}"
}

# Frontend dev-server lock holder must be alive (warmth invalid if Vite process died).
# Also sourced by chrome-e2e-preflight.sh without dev-stack.sh — must live here.
_lock_supervisor_alive() {
  [[ -f "${FRONTEND_LOCK}" ]] || return 1
  local pid
  pid="$(python3 -c "
import json, sys
from pathlib import Path
p = Path('${FRONTEND_LOCK}')
if not p.is_file():
    sys.exit(1)
data = json.loads(p.read_text())
pid = data.get('pid')
if not isinstance(pid, int):
    sys.exit(1)
print(pid)
" 2>/dev/null)" || return 1
  [[ -n "${pid}" ]] && dev_pid_alive "${pid}"
}

_frontend_port_listening() {
  local port="${FRONTEND_PORT:-$(dev_default_frontend_port)}"
  python3 -c '
import socket, sys
try:
    with socket.create_connection(("127.0.0.1", int(sys.argv[1])), timeout=0.25):
        pass
except (OSError, ValueError):
    raise SystemExit(1)
' "${port}" >/dev/null 2>&1
}

_frontend_warmup_state_file() {
  echo "${STATE_DIR}/frontend-warmth.json"
}

_frontend_lock_generation() {
  if [[ ! -f "${FRONTEND_LOCK}" ]]; then
    echo ""
    return 0
  fi
  python3 -c "
import json
from pathlib import Path
p = Path('${FRONTEND_LOCK}')
if not p.is_file():
    raise SystemExit(0)
data = json.loads(p.read_text())
parts = [str(data.get('pid', '')), str(data.get('startedAt', '')), str(data.get('port', ''))]
print(':'.join(parts))
" 2>/dev/null || true
}

_frontend_source_fingerprint() {
  local lib_dir py
  lib_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  py="${PREFLIGHT_PY:-python3}"
  "${py}" - "${lib_dir}" "${FRONTEND_DIR}" <<'PY' 2>/dev/null || true
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from e2e_core.frontend_fingerprint import frontend_source_fingerprint

print(frontend_source_fingerprint(Path(sys.argv[2])))
PY
}

_frontend_warmth_recorded() {
  local state_file gen source_fingerprint
  state_file="$(_frontend_warmup_state_file)"
  gen="$(_frontend_lock_generation)"
  source_fingerprint="$(_frontend_source_fingerprint)"
  [[ -n "${gen}" ]] || return 1
  [[ -n "${source_fingerprint}" ]] || return 1
  [[ -f "${state_file}" ]] || return 1
  _lock_supervisor_alive || return 1
  python3 -c "
import json, sys
from pathlib import Path
state = Path('${state_file}')
if not state.is_file():
    sys.exit(1)
data = json.loads(state.read_text())
if data.get('generation') != '${gen}':
    sys.exit(1)
if data.get('source_fingerprint') != '${source_fingerprint}':
    sys.exit(1)
sys.exit(0)
" 2>/dev/null
}

_frontend_save_warmth() {
  local state_file gen source_fingerprint client_hot_py
  state_file="$(_frontend_warmup_state_file)"
  gen="$(_frontend_lock_generation)"
  source_fingerprint="$(_frontend_source_fingerprint)"
  [[ -n "${gen}" ]] || return 0
  [[ -n "${source_fingerprint}" ]] || return 1
  client_hot_py="False"
  if [[ "${1:-}" == "true" ]]; then
    client_hot_py="True"
  fi
  mkdir -p "${STATE_DIR}"
  python3 -c "
import json, datetime
from pathlib import Path
payload = {
    'generation': '${gen}',
    'source_fingerprint': '${source_fingerprint}',
    'warmed_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
    'url': '${APP_URL}/',
    'client_hot': ${client_hot_py},
}
if ${client_hot_py}:
    payload['client_warmed_at'] = payload['warmed_at']
Path('${state_file}').write_text(json.dumps(payload, indent=2) + '\n')
"
}

_frontend_clear_warmth() {
  local state_file
  state_file="$(_frontend_warmup_state_file)"
  rm -f "${state_file}" 2>/dev/null || true
  _client_warmup_release_lock
}

_frontend_curl_seconds() {
  curl -sf --max-time 5 -o /dev/null -w "%{time_total}" "${APP_URL}/" 2>/dev/null || return 1
}

_frontend_html_probe_ok() {
  # W2 #4: SSOT dual probe — fresh TCP connect + first-packet HTML (not cached urlopen 200).
  local py probe_timeout
  py="${PREFLIGHT_PY:-python3}"
  probe_timeout="$(_attach_ui_probe_timeout_sec)"
  "${py}" - "${_MYRM_WARMUP_LIB_DIR}" "${APP_URL}" "${probe_timeout}" <<'PY' 2>/dev/null
import sys
sys.path.insert(0, sys.argv[1])
from e2e_core.endpoint_health import frontend_tcp_html_probe_ok
sys.exit(0 if frontend_tcp_html_probe_ok(sys.argv[2], timeout_sec=float(sys.argv[3])) else 1)
PY
}

_frontend_compile_hot_status() {
  if ! _frontend_port_listening; then
    echo "down"
    return 0
  fi
  # W2 #4: cached warmth must not fake liveness — require live TCP+HTML before any "yes".
  if ! _frontend_html_probe_ok; then
    echo "no"
    return 0
  fi
  if _frontend_warmth_recorded; then
    echo "yes"
    return 0
  fi
  local timing
  if timing="$(_frontend_curl_seconds)"; then
    if awk -v t="${timing}" -v fast="${FRONTEND_WARM_FAST_SEC}" 'BEGIN { exit (t <= fast ? 0 : 1) }'; then
      echo "yes"
      return 0
    fi
    echo "compiling"
    return 0
  fi
  echo "no"
}

_warmup_frontend_compile() {
  if _frontend_warmth_recorded; then
    echo "STACK_OK: frontend shell_hot (cached warmth)"
    return 0
  fi

  local streak=0
  local i timing
  for i in $(seq 1 "${FRONTEND_WARM_MAX_SEC}"); do
    if ! _frontend_port_listening; then
      streak=0
      echo "STACK_WAIT: frontend port not listening (${i}/${FRONTEND_WARM_MAX_SEC}s)..." >&2
      sleep 1
      continue
    fi

    if timing="$(_frontend_curl_seconds)"; then
      if awk -v t="${timing}" -v fast="${FRONTEND_WARM_FAST_SEC}" 'BEGIN { exit (t <= fast ? 0 : 1) }'; then
        streak=$((streak + 1))
        if [[ "${streak}" -ge "${FRONTEND_WARM_STREAK}" ]]; then
          _frontend_save_warmth
          echo "STACK_OK: frontend shell_hot (${timing}s x${FRONTEND_WARM_STREAK})"
          return 0
        fi
        echo "STACK_WAIT: frontend warm streak ${streak}/${FRONTEND_WARM_STREAK} (${timing}s)..." >&2
      else
        streak=0
        echo "STACK_WAIT: frontend compiling (${timing}s)..." >&2
      fi
    else
      streak=0
      echo "STACK_WAIT: frontend HTTP not ready (${i}/${FRONTEND_WARM_MAX_SEC}s)..." >&2
    fi
    sleep 1
  done

  echo "STACK_FAIL: frontend shell_hot not reached within ${FRONTEND_WARM_MAX_SEC}s — check ${FRONTEND_LOG}" >&2
  return 1
}

_frontend_root_probe_seconds() {
  local probe_timeout
  probe_timeout="$(_attach_ui_probe_timeout_sec)"
  curl -sf --connect-timeout 5 --max-time "${probe_timeout}" -o /dev/null -w "%{time_total}" "${APP_URL}/" 2>/dev/null || return 1
}

_frontend_liveness_probe_seconds() {
  local probe_timeout
  probe_timeout="$(_attach_ui_stale_probe_timeout_sec)"
  curl -sf --connect-timeout 3 --max-time "${probe_timeout}" -o /dev/null -w "%{time_total}" "${APP_URL}/" 2>/dev/null || return 1
}

# parallel Vite compile may flap HTTP 000 immediately after ensure OK — require warm streak.
_frontend_post_heal_warm_streak_ok() {
  # The cap must cover a cold Vite compile. Reading it from dev_gate.contract —
  # the same SSOT the preflight passes down — keeps a single number instead of a
  # duplicated 60s default that would starve a 72s+ cold compile.
  local max_sec="${MYRM_UI_HEAL_POST_ENSURE_MAX_SEC:-}"
  if [[ ! "${max_sec}" =~ ^[0-9]+$ || "${max_sec}" -le 0 ]]; then
    max_sec="$("${PREFLIGHT_PY:-python3}" -c "
import sys
sys.path.insert(0, '${_MYRM_WARMUP_LIB_DIR}')
from dev_gate.contract import attach_ui_heal_post_ensure_max_sec
print(attach_ui_heal_post_ensure_max_sec())
" 2>/dev/null)"
  fi
  [[ "${max_sec}" =~ ^[0-9]+$ && "${max_sec}" -gt 0 ]] || max_sec=120
  local streak_required="${FRONTEND_WARM_STREAK}" streak=0 i timing="" pressure=0 slow_band=""
  slow_band="$(_attach_ui_stale_slow_sec)"
  pressure="$("${PREFLIGHT_PY:-python3}" -c "
import sys
sys.path.insert(0, '${_MYRM_WARMUP_LIB_DIR}')
from dev_gate.contract.parallel_pressure import parallel_chrome_e2e_pressure
print(parallel_chrome_e2e_pressure())
" 2>/dev/null || echo 0)"
  if [[ "${pressure}" =~ ^[0-9]+$ && "${pressure}" -ge 1 ]]; then
    streak_required=1
    local scaled=$((60 + pressure * 6))
    if [[ "${scaled}" -gt "${max_sec}" ]]; then
      max_sec="${scaled}"
    fi
  fi
  for i in $(seq 1 "${max_sec}"); do
    if timing="$(_frontend_liveness_probe_seconds)"; then
      if awk -v t="${timing}" -v slow="${slow_band}" 'BEGIN { exit (t <= slow ? 0 : 1) }'; then
        streak=$((streak + 1))
        if [[ "${streak}" -ge "${streak_required}" ]]; then
          echo "${timing}"
          return 0
        fi
        echo "CHROME_E2E_HEAL: post-ensure warm streak ${streak}/${streak_required} (${timing}s)..." >&2
      else
        streak=0
        echo "CHROME_E2E_HEAL: post-ensure still slow (${timing}s)..." >&2
      fi
    else
      streak=0
      echo "CHROME_E2E_HEAL: post-ensure HTTP not ready (${i}/${max_sec}s)..." >&2
    fi
    sleep 1
  done
  return 1
}

# Wave-safe heal: detect LISTEN-but-slow / stale warmth (black-screen class) and cold-start Vite.
_heal_shared_ui_if_stale() {
  local stack="${MYRM_DEV_STACK:-}"
  local timing="" reason=""
  # The staleness verdict compares a probe against the same bound the warm-streak gate uses; leaving this
  # unset aborts the whole attach under ``set -u`` before the UI can be healed.
  local slow_band
  slow_band="$(_attach_ui_stale_slow_sec)"
  if ! _frontend_port_listening; then
    reason="port_down"
  elif timing="$(_frontend_liveness_probe_seconds)"; then
    if awk -v t="${timing}" -v slow="${slow_band}" 'BEGIN { exit (t <= slow ? 0 : 1) }'; then
      return 0
    fi
    reason="slow_${timing}s"
  else
    reason="http_fail"
  fi
  [[ -n "${stack}" && -f "${stack}" ]] || {
    echo "CHROME_E2E_HEAL_SKIP: shared UI stale (${reason}) but MYRM_DEV_STACK missing" >&2
    return 1
  }
  local monorepo_root heal_py outcome timing_after=""
  monorepo_root="$(cd "$(dirname "${stack}")/../../.." && pwd)"
  heal_py="${_MYRM_WARMUP_LIB_DIR}/e2e_core/warm_ui_heal.py"
  for heal_attempt in 1 2; do
    echo "CHROME_E2E_HEAL: shared UI stale (${reason}) — frontend-only ensure ${heal_attempt}/2" >&2
    _frontend_clear_warmth
    outcome="$("${PREFLIGHT_PY:-python3}" "${heal_py}" attach "${monorepo_root}" 2>&1 | tail -1 || true)"
    if timing_after="$(_frontend_post_heal_warm_streak_ok)"; then
      echo "CHROME_E2E_HEAL_OK: shared UI ${timing_after}s after frontend-only ensure (${outcome})" >&2
      return 0
    fi
    if [[ "${heal_attempt}" -eq 1 && "${outcome}" == "follower_timeout" ]]; then
      echo "CHROME_E2E_HEAL: attach frontend heal deferred — retry after leader window" >&2
      sleep 5
      continue
    fi
    if [[ "${heal_attempt}" -eq 1 ]]; then
      echo "CHROME_E2E_HEAL: frontend-only ensure failed — supervisor fallback (wave-safe frontend heal)" >&2
      if bash "${stack%/*}/stack-supervisor.sh" rpc ping >/dev/null 2>&1; then
        outcome="$("${PREFLIGHT_PY:-python3}" "${heal_py}" attach "${monorepo_root}" 2>&1 | tail -1 || true)"
        if timing_after="$(_frontend_post_heal_warm_streak_ok)"; then
          echo "CHROME_E2E_HEAL_OK: shared UI ${timing_after}s after supervisor frontend fallback (${outcome})" >&2
          return 0
        fi
      fi
    fi
  done
  echo "CHROME_E2E_HEAL_FAIL: shared UI still unhealthy after frontend-only ensure (2 attempts)" >&2
  return 1
}
