/**
 * [INPUT]
 * - public/preview-runtime/react-preview-runtime.js and tailwind-browser.js (POS: 构建生成的本地离线资源)
 *
 * [OUTPUT]
 * - PreviewRuntimeAssets / loadPreviewRuntimeAssets / clearPreviewRuntimeAssetsCache
 *
 * [POS]
 * 只从本机同源地址读取离线预览运行时与 Tailwind 浏览器 JIT 源码，绝不访问外网；成功后缓存 Promise，
 * 失败清除缓存以便重试。
 */

export interface PreviewRuntimeAssets {
  runtimeSource: string;
  tailwindSource: string;
}

const RUNTIME_URL = '/preview-runtime/react-preview-runtime.js';
const TAILWIND_URL = '/preview-runtime/tailwind-browser.js';

let cache: Promise<PreviewRuntimeAssets> | null = null;

async function fetchLocalAsset(url: string): Promise<string> {
  const response = await fetch(url, { cache: 'force-cache' });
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

export function loadPreviewRuntimeAssets(): Promise<PreviewRuntimeAssets> {
  if (!cache) {
    cache = Promise.all([fetchLocalAsset(RUNTIME_URL), fetchLocalAsset(TAILWIND_URL)])
      .then(([runtimeSource, tailwindSource]) => ({ runtimeSource, tailwindSource }))
      .catch((error: unknown) => {
        cache = null;
        throw error;
      });
  }
  return cache;
}

export function clearPreviewRuntimeAssetsCache(): void {
  cache = null;
}
