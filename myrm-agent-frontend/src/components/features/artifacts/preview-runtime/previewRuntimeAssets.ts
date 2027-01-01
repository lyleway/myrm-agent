/**
 * [INPUT]
 * - public/preview-runtime/react-preview-runtime.js and tailwind-browser.js (POS: 构建生成的本地离线资源)
 *
 * [OUTPUT]
 * - PreviewRuntimeAssets / loadPreviewRuntimeAssets / loadPreviewTailwindAsset / clearPreviewRuntimeAssetsCache
 *
 * [POS]
 * 只从本机同源地址读取离线预览运行时与 Tailwind 浏览器 JIT 源码，绝不访问外网；按资产分别缓存 Promise，
 * 失败清除缓存以便重试；LivePrototype 只需 Tailwind，避免下载未使用的 React 运行时。
 */

export interface PreviewRuntimeAssets {
  runtimeSource: string;
  tailwindSource: string;
}

const RUNTIME_URL = '/preview-runtime/react-preview-runtime.js';
const TAILWIND_URL = '/preview-runtime/tailwind-browser.js';

let runtimeCache: Promise<string> | null = null;
let tailwindCache: Promise<string> | null = null;
let combinedCache: Promise<PreviewRuntimeAssets> | null = null;

async function fetchLocalAsset(url: string): Promise<string> {
  const response = await fetch(url, { cache: 'no-cache' });
  if (!response.ok) {
    throw new Error(`Preview asset unavailable (${response.status}): ${url}`);
  }
  const text = await response.text();
  if (!text.trim()) {
    throw new Error(`Preview asset is empty: ${url}`);
  }
  if (/<\/script/i.test(text) || /<!--/.test(text)) {
    throw new Error(`Preview asset contains an unsafe inline script sequence: ${url}`);
  }
  return text;
}

export function loadPreviewTailwindAsset(): Promise<string> {
  if (!tailwindCache) {
    tailwindCache = fetchLocalAsset(TAILWIND_URL).catch((error: unknown) => {
      tailwindCache = null;
      throw error;
    });
  }
  return tailwindCache;
}

function loadPreviewRuntimeSource(): Promise<string> {
  if (!runtimeCache) {
    runtimeCache = fetchLocalAsset(RUNTIME_URL).catch((error: unknown) => {
      runtimeCache = null;
      throw error;
    });
  }
  return runtimeCache;
}

export function loadPreviewRuntimeAssets(): Promise<PreviewRuntimeAssets> {
  if (!combinedCache) {
    combinedCache = Promise.all([loadPreviewRuntimeSource(), loadPreviewTailwindAsset()])
      .then(([runtimeSource, tailwindSource]) => ({ runtimeSource, tailwindSource }))
      .catch((error: unknown) => {
        combinedCache = null;
        throw error;
      });
  }
  return combinedCache;
}

export function clearPreviewRuntimeAssetsCache(): void {
  runtimeCache = null;
  tailwindCache = null;
  combinedCache = null;
}
