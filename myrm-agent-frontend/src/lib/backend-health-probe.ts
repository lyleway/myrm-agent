/**
 * [INPUT]
 * - `@/lib/deploy-mode` runtime mode and page-local backend base URL
 * - `@/lib/tauri` desktop sidecar health bridge
 * - `@/lib/utils/networkResilience` abortable poll wait
 *
 * [OUTPUT]
 * Stateless backend health probes and bounded polling primitives; the readiness budget
 * (60 s for dev servers and WebUI, 135 s inside the desktop shell, which waits up to 120 s itself).
 *
 * [POS]
 * Leaf transport module. It must not depend on platform readiness or API gates.
 */
import { getBackendBaseUrl, getDeployMode } from '@/lib/deploy-mode';
import { isTauriEnvironment, tauriBackend } from '@/lib/tauri';
import { abortableDelay } from '@/lib/utils/networkResilience';

export type BackendDevMode = 'split_dev' | 'standalone_webui';

export interface BackendSystemStatusPayload {
  database_recovered?: boolean;
  database_degraded?: boolean;
  /** The default vector store opened in memory only, so its contents are not persisted. */
  vector_degraded?: boolean;
}

export interface BackendHealthPayload {
  status: string;
  runtime_id?: string;
  dev_mode?: BackendDevMode;
  listen_port?: number;
  listen_host?: string;
  backend_port?: number;
  webui_dev_port?: number | null;
  system_status?: BackendSystemStatusPayload;
}

/** Poll cadence of the frontend readiness gate; the desktop shell polls on its own schedule. */
export const BACKEND_HEALTH_POLL_INTERVAL_MS = 500;
// A cold local backend needs ~20 s on a warm machine (measured: 95 health probes
// against the real data directory), and slower disks can take longer. 120 × 500 ms
// gives the readiness gate a 60 s budget so early-navigated UI skeletons resolve
// while the backend is still importing.
export const BACKEND_HEALTH_MAX_ATTEMPTS = 120;
// Inside the desktop shell the sidecar belongs to the shell: it gives a cold backend
// `BACKEND_STARTUP_TIMEOUT` (120 s, `runtime/python_backend.rs`) before it kills the process and
// emits `backend-start-failed`. A gate that gave up earlier would report "unreachable" for a
// backend the shell is still starting, which skips the pending-approvals recovery and puts config
// sync offline. 270 × 500 ms = 135 s outlasts the shell; `verify-launch-contract.sh` pins that.
export const DESKTOP_BACKEND_HEALTH_MAX_ATTEMPTS = 270;

/** Attempts the readiness gate polls `/health` for in the current deploy mode. */
export function getBackendHealthMaxAttempts(): number {
  return getDeployMode() === 'tauri' ? DESKTOP_BACKEND_HEALTH_MAX_ATTEMPTS : BACKEND_HEALTH_MAX_ATTEMPTS;
}

export interface WaitForBackendReadyOptions {
  signal?: AbortSignal;
  pollIntervalMs?: number;
  maxAttempts?: number;
}

export async function fetchBackendHealth(): Promise<BackendHealthPayload | null> {
  try {
    const backendBase = getBackendBaseUrl();
    const healthPath = backendBase ? `${backendBase}/api/v1/health` : '/api/v1/health';
    const response = await fetch(healthPath, { cache: 'no-store' });
    if (!response.ok) {
      return null;
    }
    return (await response.json()) as BackendHealthPayload;
  } catch {
    return null;
  }
}

async function probeBackendReadyOnce(): Promise<boolean> {
  if (isTauriEnvironment()) {
    try {
      return await tauriBackend.checkHealth();
    } catch {
      return false;
    }
  }

  const payload = await fetchBackendHealth();
  return payload?.status === 'healthy';
}

/** One-shot backend health probe for UI that must fail fast. */
export async function checkBackendReadyOnce(): Promise<boolean> {
  return probeBackendReadyOnce();
}

const TAURI_RUNTIME_POLL_INTERVAL_MS = 50;
const TAURI_RUNTIME_MAX_ATTEMPTS = 60;

/** Wait until Tauri injects `window.__TAURI__`; no-op outside Tauri mode. */
export async function waitForTauriRuntime(options: WaitForBackendReadyOptions = {}): Promise<boolean> {
  if (typeof window === 'undefined' || getDeployMode() !== 'tauri') {
    return true;
  }

  const pollIntervalMs = options.pollIntervalMs ?? TAURI_RUNTIME_POLL_INTERVAL_MS;
  const maxAttempts = options.maxAttempts ?? TAURI_RUNTIME_MAX_ATTEMPTS;

  for (let attempt = 0; attempt < maxAttempts; attempt += 1) {
    if (options.signal?.aborted) {
      return false;
    }
    if (isTauriEnvironment()) {
      return true;
    }
    if (attempt < maxAttempts - 1) {
      try {
        await abortableDelay(pollIntervalMs, options.signal);
      } catch {
        return false;
      }
    }
  }

  return isTauriEnvironment();
}

/** Poll until backend responds healthy or the bounded attempts exhaust. */
export async function waitForBackendReady(options: WaitForBackendReadyOptions = {}): Promise<boolean> {
  if (getDeployMode() === 'tauri') {
    await waitForTauriRuntime(options);
  }

  const pollIntervalMs = options.pollIntervalMs ?? BACKEND_HEALTH_POLL_INTERVAL_MS;
  const maxAttempts = options.maxAttempts ?? getBackendHealthMaxAttempts();

  for (let attempt = 0; attempt < maxAttempts; attempt += 1) {
    if (options.signal?.aborted) {
      return false;
    }
    if (await probeBackendReadyOnce()) {
      return true;
    }
    if (attempt < maxAttempts - 1) {
      try {
        await abortableDelay(pollIntervalMs, options.signal);
      } catch {
        return false;
      }
    }
  }

  return false;
}
