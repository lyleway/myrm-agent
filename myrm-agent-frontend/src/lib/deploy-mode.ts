/**
 * [INPUT]
 * - window.MYRM_RUNTIME_CONFIG 与 process.env.VITE_DEPLOY_MODE / VITE_API_BASE_URL / VITE_BACKEND_BASE_URL (POS: 前端运行时配置；运行时覆盖优先)
 * - constants/brand::OFFICIAL_DOCS_URL (POS: 官方文档站根地址，`getDocsUrl` 未配置 `VITE_DOCS_URL` 时的默认基地址)
 *
 * [OUTPUT]
 * - isTauriRuntime: Tauri 运行时判定。
 * - getDeployMode: 解析当前前端部署模式。
 * - isLocalMode: 判断是否处于本地模式。
 * - getApiBaseUrl: 返回安全的 API 基础地址。
 * - resolveE2eApiBase: 已校验的 E2E 绑定注入的私有后端 origin（所有 E2E 感知调用点读的唯一开关）；生产构建恒为 null。
 * - getBackendBaseUrl: 返回安全的后端基础地址。
 * - getDocsUrl: 按界面语言返回文档页面外链（路径不含文档站前缀；`locale` 为 `zh` 时指向中文译文）。
 * - normalizeConfiguredBaseUrl: 规范化并校验配置的 URL。
 * - RemoteGatewayConfig: 远程网关配置接口。
 * - getRemoteGatewayConfig / setRemoteGatewayConfig: localStorage 远程网关配置读写。
 * - isRemoteGatewayActive: 是否正在使用远程网关模式。
 * - setRuntimeTauriBackendPort / getRuntimeTauriBackendPort: 运行时内存级 Tauri 后端端口 SSOT 覆盖与读取。
 * - resolveTauriBackendPort: 桌面/WebUI 模式下实际 Python 服务（API + 静态 SPA）端口。
 *
 * [POS]
 * 前端部署模式与基础地址解析层。统一判定本地、桌面和沙箱环境，并阻断 `undefined` 之类的脏配置进入请求链路。
 */
/**
 * 前端运行环境检测工具
 *
 * 前端运行环境（注意：与后端 DEPLOY_MODE 是两个独立概念）：
 * - TAURI: Tauri 桌面客户端 WebView（后端 DEPLOY_MODE=local）
 * - LOCAL: 浏览器独立访问 WebUI（后端 DEPLOY_MODE=local）
 * - SANDBOX: 沙箱模式（后端 DEPLOY_MODE=sandbox）
 *
 * TAURI 和 LOCAL 统称"本地模式"，共享相同的前端行为（本地后端、本地存储）。
 * 使用 isLocalMode() 判断是否为本地模式。
 *
 * Tauri WebView 在 loopback dev host（127.0.0.1/localhost，含 Tauri devUrl :3000 与 Chrome E2E）
 * 走同源 `/api/v1` 代理；发布版 WebView 托管于 13000，直连 Python 服务端口。
 *
 * ## 配置方式
 *
 * 通过环境变量 `VITE_DEPLOY_MODE` 配置（推荐）：
 * - `.env.local`: `VITE_DEPLOY_MODE=sandbox` 或 `tauri` 或 `local`
 * - 构建时注入: `VITE_DEPLOY_MODE=tauri npm run build`
 *
 * ## 检测优先级（从高到低）
 *
 * 1. **环境变量**（`VITE_DEPLOY_MODE`）
 *    - 构建时或运行时配置
 *    - 标准的 12-Factor App 配置方式
 *    - SaaS：`VITE_API_BASE_URL=https://<cp-host>/proxy/me/api/v1`
 *
 * 2. **默认值**：tauri（Tauri 桌面客户端的 WebView 环境）
 */

import {
  addRemoteProfile,
  getActiveRemoteProfile,
  listRemoteProfiles,
  resolveProfileApiBase,
  setActiveRemoteProfileId,
} from './remote-profiles';
import { OFFICIAL_DOCS_URL } from './constants/brand';

export type DeployMode = 'tauri' | 'local' | 'sandbox';

const LOCAL_MODES: ReadonlySet<DeployMode> = new Set(['tauri', 'local']);
const FALLBACK_API_BASE_URL = 'http://127.0.0.1:8080/api/v1';
const FALLBACK_BACKEND_BASE_URL = 'http://127.0.0.1:8080';

export interface RuntimeConfig {
  deployMode?: string;
  apiBaseUrl?: string;
  backendBaseUrl?: string;
  docsUrl?: string;
  /** Verified managed local service port injected into desktop SPA HTML by the Rust static server. */
  tauriBackendPort?: number;
}

declare global {
  interface Window {
    MYRM_RUNTIME_CONFIG?: RuntimeConfig;
  }
}

function readRuntimeConfig(): RuntimeConfig {
  if (typeof window === 'undefined') {
    return {};
  }
  const config = window.MYRM_RUNTIME_CONFIG;
  return config && typeof config === 'object' ? config : {};
}

function readRuntimeValue(key: keyof RuntimeConfig): string | undefined {
  const value = readRuntimeConfig()[key];
  return typeof value === 'string' && value.trim() ? value : undefined;
}

// ── Remote Gateway (Tauri Desktop → Remote Server) ──────────────────────────
const LOCAL_TOKEN_BACKUP_KEY = 'myrm-local-auth-token-backup';

export interface RemoteGatewayConfig {
  enabled: boolean;
  url: string;
}

export function getRemoteGatewayConfig(): RemoteGatewayConfig | null {
  if (typeof window === 'undefined') {
    return null;
  }
  const active = getActiveRemoteProfile();
  if (!active) {
    return null;
  }
  return { enabled: true, url: resolveProfileApiBase(active) };
}

export function setRemoteGatewayConfig(config: RemoteGatewayConfig | null): void {
  if (typeof window === 'undefined') {
    return;
  }
  if (!config || !config.enabled) {
    setActiveRemoteProfileId(null);
    restoreLocalAuthToken();
    return;
  }
  const url = config.url.trim().replace(/\/+$/, '');
  const existing = listRemoteProfiles().find((p) => p.url === url);
  if (existing) {
    setActiveRemoteProfileId(existing.id);
  } else {
    addRemoteProfile('Remote server', url);
  }
  backupLocalAuthToken();
}

export function isRemoteGatewayActive(): boolean {
  return isTauriRuntime() && getRemoteGatewayConfig() !== null;
}

/** Keeps the pre-remote local session token so disconnecting can restore it; the first backup is never overwritten. */
export function backupLocalAuthToken(): void {
  if (typeof window === 'undefined') {
    return;
  }
  const current = window.localStorage.getItem('auth_token');
  if (!current) {
    return;
  }
  // 防覆盖：首次进入 remote 前的本地 token 保持原样（含 WebUI 密码 token），
  // 远程间切换（remote A → remote B）不污染本地备份。
  if (window.localStorage.getItem(LOCAL_TOKEN_BACKUP_KEY)) {
    return;
  }
  window.localStorage.setItem(LOCAL_TOKEN_BACKUP_KEY, current);
}

function restoreLocalAuthToken(): void {
  if (typeof window === 'undefined') {
    return;
  }
  const backup = window.localStorage.getItem(LOCAL_TOKEN_BACKUP_KEY);
  if (backup) {
    window.localStorage.setItem('auth_token', backup);
    window.localStorage.removeItem(LOCAL_TOKEN_BACKUP_KEY);
  }
}
/** Desktop sidecar default; mirrors BackendConfig when enable_webui_mode=false. */
const TAURI_DESKTOP_API_PORT = 8080;
/** WebUI sidecar default; mirrors SystemConfig.api_port when enable_webui_mode=true. */
const TAURI_WEBUI_API_PORT = 25808;
const INVALID_BASE_URL_VALUES = new Set(['undefined', 'null']);

export function normalizeConfiguredBaseUrl(value: string | null | undefined, fallback: string): string {
  const candidate = value?.trim();
  if (!candidate) {
    return fallback;
  }
  if (INVALID_BASE_URL_VALUES.has(candidate.toLowerCase())) {
    return fallback;
  }

  try {
    const parsed = new URL(candidate);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
      return fallback;
    }
  } catch {
    return fallback;
  }

  return candidate.replace(/\/+$/, '');
}

/**
 * 检测是否运行在 Tauri 桌面端（基于 window.__TAURI__ 运行时检测，不受配置覆盖影响）
 */
export function isTauriRuntime(): boolean {
  if (typeof window === 'undefined') {
    return false;
  }
  return '__TAURI__' in window;
}

const VALID_MODES: ReadonlySet<string> = new Set<DeployMode>(['tauri', 'local', 'sandbox']);

function isValidDeployMode(value: string): value is DeployMode {
  return VALID_MODES.has(value);
}

/**
 * 从环境变量获取部署模式
 */
function getDeployModeFromEnv(): DeployMode | null {
  const runtimeMode = readRuntimeValue('deployMode');
  if (runtimeMode && isValidDeployMode(runtimeMode)) {
    return runtimeMode;
  }
  const envMode = process.env.VITE_DEPLOY_MODE;
  if (envMode && isValidDeployMode(envMode)) {
    return envMode;
  }
  return null;
}

/**
 * 是否为本地模式（TAURI 或 LOCAL）
 *
 * 本地模式共享相同的前端行为：使用本地后端、本地存储、单用户。
 */
export function isLocalMode(): boolean {
  return LOCAL_MODES.has(getDeployMode());
}

/** Loopback browser dev (WebUI :3000, Chrome E2E) — integration tabs must stay reachable. */
export function isLoopbackDevHost(): boolean {
  if (typeof window === 'undefined') {
    return false;
  }
  const host = window.location.hostname;
  return host === '127.0.0.1' || host === 'localhost';
}

/** Local/Tauri deploy mode or loopback WebUI dev host. */
export function showsLocalIntegrationTabs(): boolean {
  return isLocalMode() || isLoopbackDevHost();
}

/** Dev Gate Chrome E2E host — SSOT for integration tabs and MCP surface probes. */
export function isDevGateHost(): boolean {
  return showsLocalIntegrationTabs();
}

/**
 * 获取当前部署模式
 *
 * 检测优先级：显式 sandbox 构建 > 环境变量 > 默认 tauri
 */
export function getDeployMode(): DeployMode {
  if (typeof window === 'undefined') {
    return getDeployModeFromEnv() ?? 'tauri';
  }

  const envMode = getDeployModeFromEnv();
  if (envMode === 'sandbox') {
    return 'sandbox';
  }

  if (envMode) {
    return envMode;
  }

  return 'tauri';
}

/**
 * 检测是否为 Sandbox 模式
 */
export function isSandbox(): boolean {
  return getDeployMode() === 'sandbox';
}

/**
 * SaaS/sandbox CP auth UI for the active deploy mode (runtime config overrides compile-time env).
 */
export function isSandboxAuthBuild(): boolean {
  return getDeployMode() === 'sandbox';
}

/** What the server said: the request carries no valid sign-in (401), or refuses what the signed-in visitor may do (403). */
export type AuthFailure = 'unauthenticated' | 'forbidden';

/**
 * Whether an authentication failure signs the visitor out and sends the page to /auth/login.
 *
 * Sandbox builds and a Tauri Desktop on a remote gateway do it for both kinds. A browser tab that reaches this server
 * over the network (a phone or another computer on the LAN, a tunnel) does it for `unauthenticated` only: a 401 on a
 * password-protected host leaves it no other way to the login page, while a 403 is a feature or permission refusal
 * that signing in again cannot lift. The paired phone's remote surface is left out: the phone holds a pair token, not
 * the password, and the requests the page shell makes in the background lie outside that token's scope, so their 401
 * does not mean the phone is signed out. A loopback tab is never challenged, and the desktop shell is left out because
 * its page host is not necessarily loopback.
 */
export function shouldRedirectToLoginOnAuthFailure(
  failure: AuthFailure,
  page: { pairedPhoneSurface: boolean },
): boolean {
  if (isSandboxAuthBuild() || isRemoteGatewayActive()) {
    return true;
  }
  const browserOverTheNetwork = typeof window !== 'undefined' && !isTauriRuntime() && !isLoopbackDevHost();
  return failure === 'unauthenticated' && browserOverTheNetwork && !page.pairedPhoneSurface;
}

/**
 * 获取本地模式下的固定用户 ID
 *
 * 本地模式（TAURI/LOCAL）为单用户，使用固定 ID 与后端 API 保持一致。
 */
export function getLocalUserId(): string {
  return 'local_user';
}

import { readTauriSystemConfigCache } from './tauri-system-config-cache';

let memoryTauriBackendPort: number | null = null;

export function setRuntimeTauriBackendPort(port: number | null): void {
  memoryTauriBackendPort = port;
}

export function getRuntimeTauriBackendPort(): number | null {
  return memoryTauriBackendPort;
}

/**
 * Resolve the Python service (API + static SPA) port in Tauri: WebUI mode uses apiPort, desktop mode is fixed 8080.
 * Mirrors Rust BackendConfig::from_system_config so browser access, tunnel and relay target the server that answers.
 */
export function resolveTauriBackendPort(config?: { enableWebUIMode: boolean; apiPort: number }): number {
  const injectedPort = readRuntimeConfig().tauriBackendPort;
  if (typeof injectedPort === 'number' && Number.isInteger(injectedPort) && injectedPort > 0 && injectedPort <= 65535) {
    return injectedPort;
  }
  if (memoryTauriBackendPort && memoryTauriBackendPort > 0) {
    return memoryTauriBackendPort;
  }
  if (config) {
    return config.enableWebUIMode && config.apiPort > 0 ? config.apiPort : TAURI_DESKTOP_API_PORT;
  }
  if (typeof window === 'undefined') {
    return TAURI_DESKTOP_API_PORT;
  }
  try {
    const cached = readTauriSystemConfigCache();
    if (cached?.enableWebUIMode) {
      return cached.apiPort ?? TAURI_WEBUI_API_PORT;
    }
    const storage = window.localStorage;
    const raw = storage ? storage.getItem('myrm-tauri-system-config') : null;
    if (raw) {
      const parsed = JSON.parse(raw) as { enableWebUIMode?: boolean; apiPort?: number };
      if (parsed.enableWebUIMode) {
        return parsed.apiPort ?? TAURI_WEBUI_API_PORT;
      }
    }
  } catch {
    // ignore malformed cache
  }
  return TAURI_DESKTOP_API_PORT;
}

function getTauriBackendPort(): number {
  return resolveTauriBackendPort();
}

/**
 * Chrome E2E SHPOIB: the private backend origin a validated binding put on the page
 * (`components/dev/e2e-runtime-bootstrap.js` or the CDP binding script). The one switch every E2E-aware call site reads; always null in a production build.
 */
export function resolveE2eApiBase(): string | null {
  if (process.env.NODE_ENV === 'production' || typeof window === 'undefined') {
    return null;
  }
  const raw = window.__MYRM_E2E_RUNTIME__?.apiBase ?? window.__MYRM_E2E_API_BASE__;
  if (typeof raw !== 'string') {
    return null;
  }
  const trimmed = raw.trim().replace(/\/+$/, '');
  try {
    const parsed = new URL(trimmed);
    if (
      (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') ||
      (parsed.hostname !== '127.0.0.1' && parsed.hostname !== 'localhost')
    ) {
      return null;
    }
    return parsed.origin;
  } catch {
    return null;
  }
}

/**
 * Get API base URL
 *
 * 本地模式: 使用本地服务 (127.0.0.1:8080)
 * Tauri Desktop: 8080（与 Rust BackendConfig 桌面模式一致）
 * Tauri WebUI: apiPort（默认 25808）
 * Sandbox 模式: 使用环境变量配置的远程服务
 */
export function getApiBaseUrl(): string {
  const e2eBase = resolveE2eApiBase();
  if (e2eBase) {
    return `${e2eBase}/api/v1`;
  }
  const remote = isTauriRuntime() ? getRemoteGatewayConfig() : null;
  if (remote) {
    return `${remote.url}/api/v1`;
  }
  if (isTauriRuntime()) {
    return `http://127.0.0.1:${getTauriBackendPort()}/api/v1`;
  }
  if (isLocalMode()) {
    return '/api/v1';
  }
  const configuredApiBase = readRuntimeValue('apiBaseUrl') ?? process.env.VITE_API_BASE_URL;
  if (!configuredApiBase) {
    return '/proxy/me/api/v1';
  }
  return normalizeConfiguredBaseUrl(configuredApiBase, FALLBACK_API_BASE_URL);
}

/**
 * 获取后端基础 URL（不含 API 路径前缀）
 */
export function getBackendBaseUrl(): string {
  const e2eBase = resolveE2eApiBase();
  if (e2eBase) {
    return e2eBase;
  }
  const remote = isTauriRuntime() ? getRemoteGatewayConfig() : null;
  if (remote) {
    return remote.url;
  }
  if (isTauriRuntime()) {
    return `http://127.0.0.1:${getTauriBackendPort()}`;
  }
  if (isLocalMode()) {
    return '';
  }
  const configuredBackendBase = readRuntimeValue('backendBaseUrl') ?? process.env.VITE_BACKEND_BASE_URL;
  if (!configuredBackendBase) {
    return '/proxy/me';
  }
  return normalizeConfiguredBaseUrl(configuredBackendBase, FALLBACK_BACKEND_BASE_URL);
}

/**
 * OpenAI-compatible Agent API base URL for external clients (Cursor, OpenAI SDK).
 * `/v1` is served by the backend directly — not under `/api/v1`.
 */
export function getAgentApiBaseUrl(): string {
  const e2eBase = resolveE2eApiBase();
  if (e2eBase) {
    return `${e2eBase}/v1`;
  }
  const backendBase = getBackendBaseUrl();
  if (backendBase) {
    return `${backendBase}/v1`;
  }
  if (isTauriRuntime()) {
    return `http://127.0.0.1:${getTauriBackendPort()}/v1`;
  }
  if (isLocalMode()) {
    return `${FALLBACK_BACKEND_BASE_URL}/v1`;
  }
  return `${normalizeConfiguredBaseUrl(readRuntimeValue('backendBaseUrl') ?? process.env.VITE_BACKEND_BASE_URL, FALLBACK_BACKEND_BASE_URL)}/v1`;
}

/**
 * SSE notification stream URL.
 *
 * 桌面/回环必须走同源代理：直连 `127.0.0.1:8080` 会被浏览器按跨源拦截
 * （后端只回 `Access-Control-Allow-Credentials`，没有 `Access-Control-Allow-Origin`），
 * 通知流一断，`useGlobalEvents` 的 `onopen` 重同步就永远不触发，界面停在旧状态。
 * 同源 `/api/v1` 代理逐帧转发 SSE（不缓冲），因此这里优先同源。
 */
export function getNotificationStreamUrl(): string {
  const e2eBase = resolveE2eApiBase();
  if (e2eBase) {
    return `${e2eBase}/api/v1/notifications/stream`;
  }
  if (isTauriRuntime() || isLoopbackDevHost()) {
    return `${getApiBaseUrl()}/notifications/stream`;
  }
  const backend = getBackendBaseUrl();
  if (backend) {
    return `${backend}/api/v1/notifications/stream`;
  }
  return `${getApiBaseUrl()}/notifications/stream`;
}

/** URL of a documentation page, in Chinese when the interface language is `zh` and in English otherwise. */
export function getDocsUrl(path: string, locale: string): string {
  const base = normalizeConfiguredBaseUrl(readRuntimeValue('docsUrl') ?? process.env.VITE_DOCS_URL, OFFICIAL_DOCS_URL);
  const normalizedPath = path.startsWith('/') ? path : `/${path}`;
  return `${base}${locale === 'zh' ? '/zh' : ''}${normalizedPath}`;
}
