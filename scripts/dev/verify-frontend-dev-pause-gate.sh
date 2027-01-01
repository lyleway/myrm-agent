#!/usr/bin/env bash
# Live integration gate: cleanup pause blocks dev-stack ensure and the dev.ts supervisor; clear-pause lifts the gate
# and an unpaused dev.ts serves the Vite SPA on its probe port.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
FRONTEND_DIR="${REPO_ROOT}/myrm-agent-frontend"
PAUSE_PY="${SCRIPT_DIR}/lib/e2e_core/frontend_dev_pause.py"
DEV_STACK="${SCRIPT_DIR}/dev-stack.sh"
PAUSE_DIR="$(mktemp -d)"
PROBE_PORT="${MYRM_FRONTEND_DEV_PAUSE_PROBE_PORT:-13099}"
PROBE_PID=""

# A paused dev-stack reclaims the frontend it finds on its port. Own namespace, state dir and port
# keep that reclaim away from the shared dev stack (:23000) and the user's stack (:3000).
mkdir -p "${PAUSE_DIR}/state"
export MYRM_RUNTIME_NAMESPACE="verify-pause-gate"
export MYRM_DEV_STATE_DIR="${PAUSE_DIR}/state"
export MYRM_FRONTEND_PORT="${PROBE_PORT}"

# shellcheck disable=SC2329 # runs through the EXIT trap below
cleanup_probe() {
  set +e
  export MYRM_FRONTEND_DEV_PAUSE_DIR="${PAUSE_DIR}"
  if [[ -n "${PROBE_PID}" ]]; then
    kill -TERM "${PROBE_PID}" 2>/dev/null || true
    wait "${PROBE_PID}" 2>/dev/null || true
  fi
  python3 "${PAUSE_PY}" clear >/dev/null 2>&1 || true
  lsof -iTCP:"${PROBE_PORT}" -sTCP:LISTEN -t 2>/dev/null | while read -r pid; do kill -TERM "${pid}" 2>/dev/null || true; done
  rm -rf "${PAUSE_DIR}" 2>/dev/null || true
  return 0
}

trap cleanup_probe EXIT

probe_port_listening() {
  lsof -iTCP:"${PROBE_PORT}" -sTCP:LISTEN -t >/dev/null 2>&1
}

export MYRM_FRONTEND_DEV_PAUSE_DIR="${PAUSE_DIR}"
PREFLIGHT_PY="${PREFLIGHT_PY:-python3}"

echo "FRONTEND_PAUSE_GATE: using isolated pause dir ${PAUSE_DIR}"

"${PREFLIGHT_PY}" "${PAUSE_PY}" write --seconds 600 --reason verify-gate >/dev/null
if ! "${PREFLIGHT_PY}" "${PAUSE_PY}" check >/dev/null; then
  echo "FRONTEND_PAUSE_GATE_FAIL: write/check paused" >&2
  exit 1
fi
echo "FRONTEND_PAUSE_GATE_OK: python write/check"

ensure_out="$(
  MYRM_FRONTEND_ENSURE_INNER=1 MYRM_FRONTEND_DEV_PAUSE_DIR="${PAUSE_DIR}" \
    bash "${DEV_STACK}" frontend-only ensure 2>&1
)" || ensure_rc=$?
ensure_rc="${ensure_rc:-0}"
if [[ "${ensure_rc}" -ne 0 ]] || ! grep -q 'STACK_FRONTEND_ONLY_ENSURE_SKIP' <<<"${ensure_out}"; then
  echo "FRONTEND_PAUSE_GATE_FAIL: dev-stack ensure did not SKIP" >&2
  echo "${ensure_out}" >&2
  exit 1
fi
echo "FRONTEND_PAUSE_GATE_OK: dev-stack frontend-only ensure SKIP"

heal_out="$(
  MYRM_SUPERVISOR_BYPASS=1 MYRM_E2E_SHPOIB=1 MYRM_FRONTEND_DEV_PAUSE_DIR="${PAUSE_DIR}" \
    bash "${DEV_STACK}" frontend-only ensure 2>&1
)" || heal_rc=$?
heal_rc="${heal_rc:-0}"
if [[ "${heal_rc}" -ne 0 ]] || ! grep -q 'paused_skip' <<<"${heal_out}"; then
  echo "FRONTEND_PAUSE_GATE_FAIL: warm_ui heal path did not paused_skip" >&2
  echo "${heal_out}" >&2
  exit 1
fi
echo "FRONTEND_PAUSE_GATE_OK: warm_ui attach paused_skip"

dev_out="$(
  cd "${FRONTEND_DIR}"
  MYRM_FRONTEND_DEV_PAUSE_DIR="${PAUSE_DIR}" MYRM_FRONTEND_PORT="${PROBE_PORT}" \
    bun run scripts/dev.ts 2>&1
)" || dev_rc=$?
dev_rc="${dev_rc:-0}"
if [[ "${dev_rc}" -ne 0 ]] || ! grep -qi 'paused\|refusing start' <<<"${dev_out}"; then
  echo "FRONTEND_PAUSE_GATE_FAIL: dev.ts did not refuse while paused" >&2
  echo "${dev_out}" >&2
  exit 1
fi
if probe_port_listening; then
  echo "FRONTEND_PAUSE_GATE_FAIL: dev.ts left listener on :${PROBE_PORT}" >&2
  exit 1
fi
echo "FRONTEND_PAUSE_GATE_OK: dev.ts refuse + no listener"

"${PREFLIGHT_PY}" "${PAUSE_PY}" clear >/dev/null
if "${PREFLIGHT_PY}" "${PAUSE_PY}" check >/dev/null 2>&1; then
  echo "FRONTEND_PAUSE_GATE_FAIL: clear-pause did not lift gate" >&2
  exit 1
fi
echo "FRONTEND_PAUSE_GATE_OK: clear-pause lifts gate"

probe_log="$(mktemp)"
(
  cd "${FRONTEND_DIR}"
  MYRM_FRONTEND_DEV_PAUSE_DIR="${PAUSE_DIR}" MYRM_FRONTEND_PORT="${PROBE_PORT}" API_PORT=8080 \
    exec bun run scripts/dev.ts
) >"${probe_log}" 2>&1 &
PROBE_PID=$!
ready=0
for _ in $(seq 1 80); do
  if curl -fsS --max-time 1 "http://127.0.0.1:${PROBE_PORT}/" >/dev/null 2>&1; then
    ready=1
    break
  fi
  if ! kill -0 "${PROBE_PID}" 2>/dev/null; then
    break
  fi
  sleep 0.25
done
if [[ "${ready}" -ne 1 ]]; then
  echo "FRONTEND_PAUSE_GATE_FAIL: unpaused dev.ts did not serve Vite on :${PROBE_PORT}" >&2
  cat "${probe_log}" >&2
  exit 1
fi
kill -TERM "${PROBE_PID}" 2>/dev/null || true
wait "${PROBE_PID}" 2>/dev/null || true
PROBE_PID=""
rm -f "${probe_log}"
for _ in $(seq 1 20); do
  probe_port_listening || break
  sleep 0.25
done
if probe_port_listening; then
  echo "FRONTEND_PAUSE_GATE_FAIL: stopped dev.ts left listener on :${PROBE_PORT}" >&2
  exit 1
fi
echo "FRONTEND_PAUSE_GATE_OK: unpaused dev.ts serves Vite and cleans up"
echo "FRONTEND_PAUSE_GATE_OK"
