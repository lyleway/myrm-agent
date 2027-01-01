/**
 * [INPUT]
 * - dev-lock::tryAttachToHealthyDevServer / acquireDevLock / assertDevLockAvailable / isDistDirInUse / readDevLock / releaseDevLock (POS: dev-server lock gate)
 * - dev-env-local::syncDevEnvLocal (POS: `.env.local` upkeep; an isolated lane only creates the file, never rewrites it)
 * - frontend-dev-pause-gate::probeFrontendDevPause / isFrontendDevPaused (POS: TS pause gate SSOT)
 * - port-cleanup::APP_DEV_PORT / killListenersOnPort / foreignListenersOnPort (POS: LISTEN-only port cleanup; never another runtime's listener)
 *
 * [OUTPUT]
 * - Vite dev server child on the configured loopback/LAN port (locale namespaces refreshed at startup and on changes)
 * - dev-server.lock owned by this supervisor; early exit when lock+HTTP prove an existing healthy dev server
 *
 * [POS]
 * Frontend dev supervisor for `bun run dev` / dev:lan / dev:clean. Respects the shared pause stamp, owns the
 * dev-server lock and supervises the Vite child process.
 */
import { execFile, spawn, spawnSync, type ChildProcess } from 'child_process';
import fs from 'fs';
import path from 'path';
import {
  acquireDevLock,
  assertDevLockAvailable,
  isDistDirInUse,
  readDevLock,
  releaseDevLock,
  tryAttachToHealthyDevServer,
} from './dev-lock';
import { syncDevEnvLocal } from './dev-env-local';
import { isFrontendDevPaused, probeFrontendDevPause } from './frontend-dev-pause-gate';
import { APP_DEV_PORT, foreignListenersOnPort, killListenersOnPort } from './port-cleanup';

const ENV_LOCAL = path.join(process.cwd(), '.env.local');
/** Lock dirs of isolated runtimes (lanes) that run side by side from this directory. */
const ISOLATED_DEV_PREFIX = '.vite-isolated-';
const SPLIT_LOCALE_SCRIPT = path.join(__dirname, 'split-locale-namespaces.mjs');
const BUILD_PREVIEW_RUNTIME_SCRIPT = path.join(__dirname, 'build-preview-runtime.mjs');

function ensureLocaleNamespaces(): void {
  const result = spawnSync(process.execPath, [SPLIT_LOCALE_SCRIPT], {
    cwd: path.join(__dirname, '..'),
    stdio: 'inherit',
  });
  if (result.status !== 0) {
    process.exit(result.status ?? 1);
  }
}

function ensurePreviewRuntime(): void {
  const result = spawnSync(process.execPath, [BUILD_PREVIEW_RUNTIME_SCRIPT], {
    cwd: path.join(__dirname, '..'),
    stdio: 'inherit',
  });
  if (result.status !== 0) {
    process.exit(result.status ?? 1);
  }
}

/** Keep generated namespaces in sync while locale JSON is edited during a long-lived dev session. */
function watchLocaleSources(): void {
  const localesDir = path.join(__dirname, '..', 'locales');
  let timer: NodeJS.Timeout | undefined;
  const resplit = (): void => {
    execFile(process.execPath, [SPLIT_LOCALE_SCRIPT], { cwd: path.join(__dirname, '..') }, () => undefined);
  };
  // persistent:false — the watcher must never keep an attach-and-exit dev.ts alive.
  fs.watch(localesDir, { persistent: false }, (_event, filename) => {
    if (!filename || !filename.endsWith('.json')) {
      return;
    }
    clearTimeout(timer);
    timer = setTimeout(resplit, 500);
    timer.unref();
  });
}

const args = process.argv.slice(2);
const clean = args.includes('--clean');
const devDir = process.env.MYRM_FRONTEND_DEV_DIR?.trim() || '.vite-dev';
const STALE_ISOLATED_DEV_MAX_AGE_MS = 24 * 60 * 60 * 1000;

ensureLocaleNamespaces();
ensurePreviewRuntime();
watchLocaleSources();
const devEnvNote = syncDevEnvLocal(
  ENV_LOCAL,
  process.env.API_PORT?.trim() || '8080',
  devDir.startsWith(ISOLATED_DEV_PREFIX),
);
if (devEnvNote) {
  console.log(devEnvNote);
}

function pruneStaleIsolatedDevDirs(): void {
  const activeDirName = path.basename(devDir);
  const now = Date.now();
  let removed = 0;
  for (const entry of fs.readdirSync(process.cwd(), { withFileTypes: true })) {
    if (!entry.isDirectory() || !entry.name.startsWith(ISOLATED_DEV_PREFIX) || entry.name === activeDirName) {
      continue;
    }
    const target = path.join(process.cwd(), entry.name);
    try {
      const ageMs = now - fs.statSync(target).mtimeMs;
      // A directory's mtime only moves when its top-level entries change, so an old lock dir
      // can still back a long-running server (e.g. the user's `myrm start` stack).
      if (ageMs < STALE_ISOLATED_DEV_MAX_AGE_MS || isDistDirInUse(target)) {
        continue;
      }
      fs.rmSync(target, { recursive: true, force: true });
      removed += 1;
    } catch {
      // ignore single-dir failures
    }
  }
  if (removed > 0) {
    console.log(`🧹 Pruned ${removed} stale ${ISOLATED_DEV_PREFIX}* director(ies) older than 24h.`);
  }
}

pruneStaleIsolatedDevDirs();

function refuseIfPauseGateBroken(context: string): void {
  const probe = probeFrontendDevPause();
  if (probe === 'missing_script' || probe === 'check_failed') {
    console.error(`❌ Frontend dev pause gate broken (${probe}) — refusing ${context} (fail-closed).`);
    process.exit(1);
  }
}

/** When paused: reclaim :port (no attach keepalive) then exit — cleanup intent is "no dev server". */
function reclaimAndExitIfPaused(): void {
  refuseIfPauseGateBroken('dev.ts startup');
  if (!isFrontendDevPaused()) {
    return;
  }
  console.error(`⏸️  Frontend dev paused (bun run cleanup). Reclaiming :${APP_DEV_PORT} and refusing start.`);
  console.error('   Lift pause: bash myrm-agent/scripts/dev/dev-stack.sh frontend-only clear-pause');
  try {
    killListenersOnPort(APP_DEV_PORT, true);
  } catch {
    // ignore
  }
  try {
    releaseDevLock();
  } catch {
    // ignore
  }
  process.exit(0);
}

reclaimAndExitIfPaused();

if (tryAttachToHealthyDevServer(APP_DEV_PORT)) {
  const lock = readDevLock();
  console.log(`✅ Dev server already healthy → http://127.0.0.1:${APP_DEV_PORT} (PID ${lock?.pid ?? 'unknown'})`);
  process.exit(0);
}

assertDevLockAvailable(APP_DEV_PORT);

if (tryAttachToHealthyDevServer(APP_DEV_PORT)) {
  const lock = readDevLock();
  console.log(
    `✅ Dev server attached after lock reconcile → http://127.0.0.1:${APP_DEV_PORT} (PID ${lock?.pid ?? 'unknown'})`,
  );
  process.exit(0);
}

reclaimAndExitIfPaused();

const viteBin = path.join(process.cwd(), 'node_modules', 'vite', 'bin', 'vite.js');
if (!fs.existsSync(viteBin)) {
  console.error(`❌ Vite not found at ${viteBin} — run bun install in myrm-agent-frontend first.`);
  process.exit(1);
}

console.log(`🧹 Freeing port ${APP_DEV_PORT} (myrm-agent-frontend only)...`);
killListenersOnPort(APP_DEV_PORT);
const foreignListeners = foreignListenersOnPort(APP_DEV_PORT);
if (foreignListeners.length > 0) {
  console.error(
    `❌ :${APP_DEV_PORT} is held by a process this dev server did not start (pid ${foreignListeners.join(', ')}) — left running.`,
  );
  console.error(`   Pick another port: MYRM_FRONTEND_PORT=<port> bun run dev`);
  process.exit(1);
}
acquireDevLock(APP_DEV_PORT);

const bindLan =
  process.env.WEBUI_DEV_BIND_ALL === '1' || process.env.WEBUI_DEV_BIND_ALL === 'true' || args.includes('--lan');
const viteArgs = [viteBin, '--port', String(APP_DEV_PORT), '--strictPort'];
if (clean) {
  viteArgs.push('--force');
  console.log('🧹 Cleaning Vite dependency cache (--force)...');
}
if (bindLan) {
  viteArgs.push('--host', '0.0.0.0');
  console.log(`🌐 LAN bind enabled (0.0.0.0:${APP_DEV_PORT}) — use intranet IP from Settings → System`);
}

const runtimeBin = process.env.MYRM_JS_RUNTIME?.trim() || process.execPath;
const childEnv: NodeJS.ProcessEnv = {
  ...process.env,
  MYRM_FRONTEND_PORT: String(APP_DEV_PORT),
  API_HOST: process.env.API_HOST?.trim() || '127.0.0.1',
  API_PORT: process.env.API_PORT?.trim() || '8080',
};

console.log(`🚀 Starting Vite dev server on port ${APP_DEV_PORT} (${runtimeBin})...`);
let child: ChildProcess | null = null;

function shutdown(code: number): void {
  if (child && child.exitCode === null) {
    try {
      child.kill('SIGTERM');
    } catch {
      // ignore
    }
  }
  killListenersOnPort(APP_DEV_PORT, true);
  releaseDevLock();
  process.exit(code);
}

for (const signal of ['SIGINT', 'SIGTERM', 'SIGHUP'] as const) {
  process.on(signal, () => {
    console.log(`\n🛑 Received ${signal}, terminating Vite dev server on :${APP_DEV_PORT}...`);
    shutdown(0);
  });
}

child = spawn(runtimeBin, viteArgs, {
  stdio: 'inherit',
  env: childEnv,
});

child.on('error', (error) => {
  console.error('❌ Failed to start Vite dev server:', error);
  shutdown(1);
});

child.on('exit', (code) => {
  console.log('🏁 Vite dev server exited with code:', code);
  shutdown(code ?? 0);
});
