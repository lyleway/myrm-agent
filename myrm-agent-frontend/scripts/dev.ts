/**
 * [INPUT]
 * - dev-lock::tryAttachToHealthyDevServer / acquireDevLock / isDistDirInUse (POS: dev-server lock gate)
 * - dev-env-local::syncDevEnvLocal (POS: `.env.local` upkeep; an isolated lane only creates the file, never rewrites it)
 * - frontend-dev-pause-gate::probeFrontendDevPause / enforceFrontendDevNotPaused (POS: TS pause gate SSOT)
 * - port-cleanup::APP_DEV_PORT / killListenersOnPort / foreignListenersOnPort (POS: LISTEN-only port cleanup; never another runtime's listener)
 * - node-runtime::ensureNodeRuntime / nodeEnv (POS: the real Node.js Next runs on; Bun is only the launcher)
 * - python-runtime::ensureDevPython (POS: the Python >= 3.11 interpreter the memory guard's probe runs on)
 * - next-supervisor::superviseNext / footprintProbe (POS: keeps one Next child alive and replaces it when its process tree outgrows the memory limit)
 *
 * [OUTPUT]
 * - Next.js dev server via `node --require next-dev-gate.cjs --require front-door-peer-hook.cjs` + next bin (Turbopack when native SWC present)
 * - Early exit when lock+HTTP prove an existing healthy dev server
 *
 * [POS]
 * Frontend dev entry (`bun run dev` / `dev:lan` / `dev:clean`). Respects shared pause stamp; supervises Next child.
 */
import { execFile, spawn, spawnSync } from 'child_process';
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
import { ensureNodeRuntime, nodeEnv } from './node-runtime';
import { footprintProbe, type NextSupervisor, superviseNext } from './next-supervisor';
import { APP_DEV_PORT, foreignListenersOnPort, killListenersOnPort } from './port-cleanup';
import { ensureDevPython } from './python-runtime';

const ENV_LOCAL = path.join(process.cwd(), '.env.local');
/** Dist dirs of isolated runtimes (lanes) that run side by side from this directory. */
const ISOLATED_DIST_PREFIX = '.next-isolated-';

const SPLIT_LOCALE_SCRIPT = path.join(__dirname, 'split-locale-namespaces.mjs');

function ensureLocaleNamespaces(): void {
  const result = spawnSync(process.execPath, [SPLIT_LOCALE_SCRIPT], {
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
const nextDistDir = process.env.MYRM_NEXT_DIST_DIR?.trim() || '.next-dev';
const STALE_ISOLATED_NEXT_MAX_AGE_MS = 24 * 60 * 60 * 1000;

ensureLocaleNamespaces();
watchLocaleSources();
const devEnvNote = syncDevEnvLocal(
  ENV_LOCAL,
  process.env.API_PORT?.trim() || '8080',
  nextDistDir.startsWith(ISOLATED_DIST_PREFIX),
);
if (devEnvNote) {
  console.log(devEnvNote);
}

function pruneStaleIsolatedNextDirs(): void {
  const activeDistName = path.basename(nextDistDir);
  const now = Date.now();
  let removed = 0;
  for (const entry of fs.readdirSync(process.cwd(), { withFileTypes: true })) {
    if (!entry.isDirectory() || !entry.name.startsWith(ISOLATED_DIST_PREFIX)) {
      continue;
    }
    if (entry.name === activeDistName) {
      continue;
    }
    const target = path.join(process.cwd(), entry.name);
    try {
      const ageMs = now - fs.statSync(target).mtimeMs;
      // A directory's mtime only moves when its top-level entries change, so an old dist dir
      // can still back a long-running server (e.g. the user's `myrm start` stack).
      if (ageMs < STALE_ISOLATED_NEXT_MAX_AGE_MS || isDistDirInUse(target)) {
        continue;
      }
      fs.rmSync(target, { recursive: true, force: true });
      removed += 1;
    } catch {
      // ignore single-dir failures
    }
  }
  if (removed > 0) {
    console.log(`🧹 Pruned ${removed} stale .next-isolated-* director(ies) older than 24h.`);
  }
}

pruneStaleIsolatedNextDirs();

/**
 * A dev cache reset must never delete the desktop production build: `.next` belongs to
 * `next build`, and the desktop shell reads `.next/standalone`. An explicit
 * MYRM_NEXT_DIST_DIR=.next would otherwise let a bundler switch erase the shipped app,
 * leaving the window with no frontend to load. Fail loudly instead of destroying it.
 */
function assertSafeToClearDevDistDir(): void {
  if (path.basename(path.resolve(nextDistDir)) !== '.next') {
    return;
  }
  if (!fs.existsSync(path.join(nextDistDir, 'standalone'))) {
    return;
  }
  throw new Error(
    `Refusing to clear ${nextDistDir}: it contains the desktop standalone build. ` +
      'Point MYRM_NEXT_DIST_DIR at an isolated dev directory (for example .next-dev).',
  );
}

if (clean) {
  assertSafeToClearDevDistDir();
  console.log(`🧹 Cleaning ${nextDistDir} directory...`);
  fs.rmSync(nextDistDir, { recursive: true, force: true });
}

/**
 * Turbopack writes this marker when it detects that its on-disk task database is
 * unusable (the upstream failure mode is a torn persist after a hard kill, which then
 * panic-loops every worker: ~900% CPU while idle, then OOM). A normal restart keeps
 * the poisoned cache and re-enters the loop, so the only recovery is to drop
 * `<distDir>/dev/cache/turbopack` before the next boot.
 */
function recoverPoisonedTurbopackCache(): void {
  const cacheRoot = path.join(process.cwd(), nextDistDir, 'dev', 'cache', 'turbopack');
  if (!fs.existsSync(path.join(cacheRoot, '__turbo_tasks_invalidated_db'))) {
    return;
  }
  try {
    fs.rmSync(cacheRoot, { recursive: true, force: true });
    console.log('TURBO_CACHE_POISON_RECOVERED: turbopack dev cache was marked invalid; removed it before boot');
  } catch (error) {
    console.warn(`TURBO_CACHE_POISON_RECOVERED_FAILED: ${String(error)}`);
  }
}

recoverPoisonedTurbopackCache();

function setupSignalHandlers(supervisor: NextSupervisor) {
  const signals: NodeJS.Signals[] = ['SIGINT', 'SIGTERM', 'SIGHUP'];

  signals.forEach((signal) => {
    process.on(signal, () => {
      console.log(`\n🛑 Received ${signal}, terminating Next.js on :${APP_DEV_PORT}...`);
      supervisor.stop();
      try {
        supervisor.child.kill('SIGTERM');
      } catch {
        // ignore
      }
      setTimeout(() => {
        killListenersOnPort(APP_DEV_PORT, true);
        normalizeSharedTsConfig();
        releaseDevLock();
        process.exit(0);
      }, 1000);
    });
  });
}

function refuseIfPauseGateBroken(context: string): void {
  const probe = probeFrontendDevPause();
  if (probe === 'missing_script' || probe === 'check_failed') {
    console.error(`❌ Frontend dev pause gate broken (${probe}) — refusing ${context} (fail-closed).`);
    process.exit(1);
  }
}

/** When paused: reclaim :port (no attach keepalive) then exit — cleanup intent is "no next". */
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

// After attach attempts: block cold start when cleanup wrote a pause stamp.
reclaimAndExitIfPaused();

// Resolved before anything is torn down: a missing runtime must fail without having freed the port.
let nodeBin: string;
try {
  nodeBin = ensureNodeRuntime({ frontendRoot: process.cwd(), envPath: process.env.PATH });
} catch (error) {
  console.error(`❌ ${error instanceof Error ? error.message : String(error)}`);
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

/**
 * Restore the shared TypeScript entry files before Next starts.
 *
 * Next writes this lane's dist paths into the shared `tsconfig.json` include list and
 * `next-env.d.ts` imports on every start. `tsconfig.json` opts out structurally by
 * declaring `extends`, but `next-env.d.ts` has no equivalent switch — Next always
 * rewrites it with the current lane's paths. Every lane therefore inherits whatever
 * dist directory ran last, and a lane that exits uncleanly keeps owning the imports
 * until some later teardown strips them.
 *
 * Because each lane is its own process, clearing the previous lane's imports here
 * makes ownership single-writer: a lane always starts from the canonical config and is
 * free to write its own. That is what every lane needs anyway — pointing
 * `next-env.d.ts` at another lane's dist directory is never correct.
 */
function normalizeSharedTsConfig(): void {
  const result = spawnSync('python3', ['scripts/strip_isolated_tsconfig.py'], {
    cwd: process.cwd(),
    encoding: 'utf-8',
  });
  if (result.status !== 0) {
    console.warn('⚠️  strip_isolated_tsconfig.py exited non-zero; continuing with Next startup');
  }
}

normalizeSharedTsConfig();

const bindLan =
  process.env.WEBUI_DEV_BIND_ALL === '1' || process.env.WEBUI_DEV_BIND_ALL === 'true' || args.includes('--lan');
const nextArgs = ['next', 'dev', '-p', String(APP_DEV_PORT)];

function nativeSwcPackage(): string | null {
  const platform = `${process.platform}-${process.arch}`;
  const map: Record<string, string> = {
    'darwin-arm64': '@next/swc-darwin-arm64',
    'darwin-x64': '@next/swc-darwin-x64',
    'linux-arm64': '@next/swc-linux-arm64-gnu',
    'linux-x64': '@next/swc-linux-x64-gnu',
  };
  const pkg = map[platform];
  if (!pkg) {
    return null;
  }
  const pkgDir = path.join(process.cwd(), 'node_modules', pkg);
  return fs.existsSync(pkgDir) ? pkg : null;
}

const forceWebpack = args.includes('--webpack');
const bundlerMode = forceWebpack ? 'webpack' : 'turbopack';
const BUNDLER_STAMP = path.join(nextDistDir, 'dev-bundler-mode');

function ensureBundlerCacheCoherent(mode: string): void {
  if (clean) {
    return;
  }
  try {
    if (fs.existsSync(BUNDLER_STAMP)) {
      const previous = fs.readFileSync(BUNDLER_STAMP, 'utf8').trim();
      if (previous && previous !== mode) {
        assertSafeToClearDevDistDir();
        console.log(`🧹 Dev bundler changed (${previous} → ${mode}) — clearing ${nextDistDir} cache...`);
        fs.rmSync(nextDistDir, { recursive: true, force: true });
      }
    }
  } catch (error) {
    console.warn('⚠️  Could not validate dev bundler cache:', error);
  }
}

if (forceWebpack) {
  nextArgs.push('--webpack');
} else if (!nativeSwcPackage()) {
  console.error('❌ Native @next/swc is missing — dev compile will be extremely slow.');
  console.error('   Run: cd open-perplexity && ./myrm setup');
  console.error('   Or pass --webpack explicitly to opt into WASM fallback (not recommended).');
  process.exit(1);
}

ensureBundlerCacheCoherent(bundlerMode);
fs.mkdirSync(nextDistDir, { recursive: true });
fs.writeFileSync(BUNDLER_STAMP, `${bundlerMode}\n`, 'utf8');
if (bindLan) {
  nextArgs.push('-H', '0.0.0.0');
  console.log(`🌐 LAN bind enabled (0.0.0.0:${APP_DEV_PORT}) — use intranet IP from Settings → System`);
}

console.log(`🚀 Starting Next.js on port ${APP_DEV_PORT}...`);
const nextBin = path.join(process.cwd(), 'node_modules', 'next', 'dist', 'bin', 'next');
const preloadGate = path.join(__dirname, 'next-dev-gate.cjs');
const peerHook = path.join(__dirname, 'front-door-peer-hook.cjs');

const requestedSampleSec = Number(process.env.MYRM_FRONTEND_FOOTPRINT_SAMPLE_SEC);
const footprintSampleSec = requestedSampleSec > 0 ? requestedSampleSec : 30;
// A restart drops the module graph and the routes that were served compile again, so the guard may fire only twice an hour before it steps aside.
const FOOTPRINT_BREAKER = { max: 2, windowMs: 60 * 60 * 1000 };
const supervisor = superviseNext({
  spawnChild: () =>
    spawn(nodeBin, ['--require', preloadGate, '--require', peerHook, nextBin, ...nextArgs.slice(1)], {
      stdio: 'inherit',
      detached: false,
      env: nodeEnv(nodeBin, process.env),
    }),
  // Next rewrites the shared tsconfig / next-env.d.ts on every start, and the old tree may still hold the port.
  beforeRespawn: () => {
    killListenersOnPort(APP_DEV_PORT, true);
    normalizeSharedTsConfig();
  },
  probe: footprintProbe({
    libDir: path.join(process.cwd(), '..', 'scripts', 'dev', 'lib'),
    python: ensureDevPython({ frontendRoot: process.cwd(), envPath: process.env.PATH }),
  }),
  onExit: (code) => {
    console.log('🏁 Next.js exited with code:', code);
    killListenersOnPort(APP_DEV_PORT, true);
    normalizeSharedTsConfig();
    releaseDevLock();
    process.exit(code ?? 0);
  },
  onSpawnError: (err) => {
    console.error('❌ Failed to start Next.js:', err);
    killListenersOnPort(APP_DEV_PORT, true);
    releaseDevLock();
    process.exit(1);
  },
  intervalMs: footprintSampleSec * 1000,
  breaker: FOOTPRINT_BREAKER,
});

setupSignalHandlers(supervisor);
