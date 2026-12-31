#!/usr/bin/env node
/**
 * 静态构建分层防回退门禁（在 `bun run build` 之后运行）。
 *
 * 预算（硬门禁，按当前实测留防回退余量，不放宽到失去拦截作用）：
 * 1. 入口 + 静态依赖去重集合：≤ 2.2 MiB / ≤ 370 个 JS；
 *    另计 modulepreload 但不在入口静态依赖里的资源（出现时仍验存在与单文件上限）。
 * 2. 入口文件自身：≤ 416 KiB。
 * 3. 入口其他单个静态 JS：≤ 320 KiB。
 * 4. 首页 `/` 路由独立分层：静态闭包 ≤ 3.35 MiB；路由主块 ≤ 860 KiB；路由其他单块 ≤ 448 KiB。
 * 5. 启动语言包：每个语言首屏 shell ≤ 480 KiB；非聊天 deferred 包不得进入入口或 `/` 路由闭包。
 * 6. 全量业务 JS（不含 preview-runtime 按需静态资产）：≤ 18 MiB / ≤ 1,100 个；完整 dist（逻辑字节）：≤ 22 MiB / ≤ 1,200 个文件。
 * 7. 入口与 `/` 路由闭包禁入重库：按 chunk 内实际包含的 node_modules 模块识别（PDF / Office / Pele /
 *    CodeMirror / 终端 / 远程桌面 / 数学 / Prism / 图布局 / DOMPurify / E2EE / sucrase），绝不依赖文件名正则。
 * 8. 离线预览静态资产：`dist/preview-runtime/` ≤ 2.2 MiB，单独计量不与业务 JS 共享 18 MiB 预算。
 *
 * 构建模块归属由 vite.config.mts 的 build-budget-report 插件写入 node_modules/.cache/，不进入 dist。
 */
import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const MiB = 1024 * 1024;
const KiB = 1024;
export const BUDGET = {
  firstScreenBytes: 2.2 * MiB,
  firstScreenFiles: 370,
  entryBytes: 416 * KiB,
  staticFileBytes: 320 * KiB,
  routeBytes: 3.35 * MiB,
  routeMainBytes: 860 * KiB,
  routeOtherBytes: 448 * KiB,
  startupLocaleBytes: 480 * KiB,
  totalJsBytes: 18 * MiB,
  totalJsFiles: 1100,
  previewRuntimeBytes: 2.2 * MiB,
  distBytes: 22 * MiB,
  distFiles: 1200,
};

/** 每个重库的归属：node_modules 下的包目录（作用域包保留 @scope/name）。 */
export const HEAVY_LIBRARIES = [
  { label: 'PDF (pdfjs-dist)', packages: ['pdfjs-dist'] },
  { label: 'Office (xlsx/docx/pptx)', packages: ['xlsx', 'docx', 'docx-preview', '@aiden0z/pptx-renderer'] },
  { label: 'Pele', packages: ['pele'] },
  { label: 'CodeMirror', packages: ['@codemirror', '@lezer'] },
  { label: 'Terminal', packages: ['@xterm'] },
  { label: 'Remote desktop', packages: ['@novnc', 'novnc'] },
  {
    label: 'Math (KaTeX)',
    packages: ['katex', 'rehype-katex', 'remark-math', 'micromark-extension-math', 'mdast-util-math'],
  },
  { label: 'Syntax highlighting (Prism)', packages: ['prismjs', 'prism-react-renderer'] },
  {
    label: 'Graph layout (xyflow/dagre/d3)',
    packages: [
      '@xyflow/react',
      '@dagrejs/dagre',
      'd3-force',
      'd3-dispatch',
      'd3-quadtree',
      'd3-timer',
      'd3-selection',
      'd3-zoom',
      'd3-drag',
      'd3-transition',
      'd3-interpolate',
      'd3-color',
      'd3-ease',
    ],
  },
  { label: 'Media preview sanitizer (DOMPurify)', packages: ['dompurify'] },
  { label: 'E2EE crypto (@noble)', packages: ['@noble/hashes', '@noble/ciphers', '@noble/curves', 'tweetnacl'] },
  { label: 'Preview compiler (sucrase)', packages: ['sucrase'] },
];

export function normalizeModuleId(id) {
  return id.replaceAll('\\', '/').split('?')[0];
}

export function heavyLibrariesInModules(modules) {
  const normalized = modules.map(normalizeModuleId);
  const hits = [];
  for (const library of HEAVY_LIBRARIES) {
    for (const pkg of library.packages) {
      const marker = `/node_modules/${pkg}/`;
      const rootMarker = `node_modules/${pkg}/`;
      if (normalized.some((id) => id.includes(marker) || id.startsWith(rootMarker))) {
        hits.push(library.label);
        break;
      }
    }
  }
  return hits;
}

function assetPath(distDir, ref) {
  return path.join(distDir, ref.replace(/^\/+/, ''));
}

function readChunkReport(root, failures) {
  const reportPath = path.join(root, 'node_modules/.cache/build-budget-report.json');
  if (!existsSync(reportPath)) {
    failures.push('缺少 chunk 模块归属报告，请先执行 bun run build（报告由 vite 构建插件写出）');
    return null;
  }
  try {
    const report = JSON.parse(readFileSync(reportPath, 'utf8'));
    if (!Array.isArray(report.chunks)) {
      throw new Error('chunks 不是数组');
    }
    return new Map(report.chunks.map((chunk) => [String(chunk.fileName).replace(/^\/+/, ''), chunk]));
  } catch (error) {
    failures.push(`chunk 模块归属报告不可读: ${error instanceof Error ? error.message : String(error)}`);
    return null;
  }
}

function readEntryRef(html) {
  const match =
    html.match(/<script[^>]*\btype="module"[^>]*\bsrc="([^"]+)"/) ??
    html.match(/<script[^>]*\bsrc="([^"]+)"[^>]*\btype="module"/);
  return match?.[1] ?? null;
}

function resolveImportRef(fromFile, ref, distDir) {
  const cleaned = ref.split(/[?#]/)[0].replace(/^\/+/, '');
  if (existsSync(path.join(distDir, cleaned))) {
    return cleaned;
  }
  return path.posix.normalize(path.posix.join(path.posix.dirname(fromFile), cleaned));
}

function collectClosure(startFile, label, chunkReport, distDir) {
  const failures = [];
  const closure = new Set([startFile]);
  const queue = [startFile];
  while (queue.length > 0) {
    const file = queue.shift();
    const chunk = chunkReport.get(file);
    if (!chunk) {
      failures.push(`chunk 模块归属报告缺少${label}: ${file}`);
      continue;
    }
    for (const ref of chunk.imports ?? []) {
      const imported = resolveImportRef(file, ref, distDir);
      if (!imported.endsWith('.js')) {
        continue;
      }
      if (!existsSync(assetPath(distDir, imported))) {
        failures.push(`${label}文件不存在: ${imported}`);
        continue;
      }
      if (!closure.has(imported)) {
        closure.add(imported);
        queue.push(imported);
      }
    }
  }
  return { closure, failures };
}

function fileSize(distDir, file) {
  const target = path.join(distDir, file);
  return existsSync(target) ? statSync(target).size : 0;
}

function largestChunks(files, distDir) {
  const sizes = [...files].map((file) => ({ file, size: fileSize(distDir, file) }));
  sizes.sort((a, b) => b.size - a.size || a.file.localeCompare(b.file));
  return sizes;
}

function findRouteChunk(chunkReport, failures) {
  const matches = [...chunkReport.values()].filter(
    (chunk) =>
      typeof chunk.facadeModuleId === 'string' &&
      normalizeModuleId(chunk.facadeModuleId).endsWith('/src/app/page.tsx'),
  );
  if (matches.length !== 1) {
    failures.push(`首页路由 chunk 识别失败（facadeModuleId 匹配 /src/app/page.tsx 的数量为 ${matches.length}）`);
    return null;
  }
  const routeChunk = matches[0];
  if (routeChunk.isDynamicEntry !== true) {
    failures.push(`首页路由 chunk 不是动态入口: ${routeChunk.fileName}`);
  }
  return routeChunk;
}

function readLocaleLanguages(root, failures) {
  const manifestPath = path.join(root, 'locales/namespaces/manifest.json');
  if (!existsSync(manifestPath)) {
    failures.push('缺少 locales/namespaces/manifest.json，无法核验启动语言包');
    return [];
  }
  try {
    const manifest = JSON.parse(readFileSync(manifestPath, 'utf8'));
    if (!Array.isArray(manifest.languages) || manifest.languages.length === 0) {
      throw new Error('languages 不是非空数组');
    }
    return manifest.languages.filter((language) => typeof language === 'string');
  } catch (error) {
    failures.push(`语言包 manifest 不可读: ${error instanceof Error ? error.message : String(error)}`);
    return [];
  }
}

function findLocaleChunk(chunkReport, locale, kind) {
  const suffix = `/locales/namespaces/${locale}/${kind}.json`;
  const matches = [...chunkReport.values()].filter((chunk) =>
    (chunk.modules ?? []).some((moduleId) => normalizeModuleId(moduleId).endsWith(suffix)),
  );
  return matches.length === 1 ? matches[0] : null;
}

export function analyzeBuild({ root = process.cwd(), distDir = path.join(root, 'dist') } = {}) {
  const failures = [];
  const indexHtml = path.join(distDir, 'index.html');
  if (!existsSync(indexHtml)) {
    failures.push('dist/index.html 不存在，请先执行 bun run build');
    return { failures, summary: null };
  }
  const html = readFileSync(indexHtml, 'utf8');
  const preloadHrefs = [...html.matchAll(/<link[^>]+rel="modulepreload"[^>]*href="([^"]+)"/g)].map((m) => m[1]);
  const entryHref = readEntryRef(html);
  const chunkReport = readChunkReport(root, failures);
  if (!entryHref) {
    failures.push('index.html 缺少 type="module" 入口脚本');
  }

  const entryFile = entryHref ? entryHref.replace(/^\/+/, '') : null;
  const entryPath = entryFile ? path.join(distDir, entryFile) : null;
  if (entryPath && !existsSync(entryPath)) {
    failures.push(`入口脚本不存在: ${entryHref}`);
  }

  let staticClosure = new Set();
  const preloadFiles = new Set();

  if (entryFile && entryPath && existsSync(entryPath) && chunkReport) {
    const result = collectClosure(entryFile, '入口静态依赖', chunkReport, distDir);
    staticClosure = result.closure;
    failures.push(...result.failures);
  }

  const preloadResolved = [];
  for (const href of preloadHrefs) {
    const file = href.replace(/^\/+/, '');
    if (!file.endsWith('.js')) {
      continue;
    }
    const target = assetPath(distDir, file);
    if (!existsSync(target)) {
      failures.push(`modulepreload 文件不存在: ${href}`);
      continue;
    }
    preloadFiles.add(file);
    preloadResolved.push(file);
  }

  for (const file of preloadResolved) {
    if (!chunkReport?.has(file)) {
      failures.push(`chunk 模块归属报告缺少 modulepreload 资源: ${file}`);
    }
  }

  // 预算 1 & 2 & 3：入口 + 静态依赖去重集合、入口自身、其他单个静态 JS。
  let firstScreenBytes = 0;
  let largestStatic = { size: 0, file: '' };
  for (const file of staticClosure) {
    const target = path.join(distDir, file);
    if (!existsSync(target)) {
      continue;
    }
    const size = statSync(target).size;
    firstScreenBytes += size;
    if (file !== entryFile && size > largestStatic.size) {
      largestStatic = { size, file };
    }
    if (file === entryFile) {
      if (size > BUDGET.entryBytes) {
        failures.push(`入口脚本 ${entryFile} 大小 ${size} 超过预算 ${BUDGET.entryBytes}`);
      }
    } else if (size > BUDGET.staticFileBytes) {
      failures.push(`入口静态依赖 ${file} 大小 ${size} 超过单文件预算 ${BUDGET.staticFileBytes}`);
    }
  }
  if (firstScreenBytes > BUDGET.firstScreenBytes) {
    failures.push(`入口 + 静态依赖总量 ${firstScreenBytes} 超过预算 ${BUDGET.firstScreenBytes}`);
  }
  if (staticClosure.size > BUDGET.firstScreenFiles) {
    failures.push(`入口 + 静态依赖 JS 数量 ${staticClosure.size} 超过预算 ${BUDGET.firstScreenFiles}`);
  }

  // 另计：modulepreload 但未被入口静态依赖引用的资源仍会随首屏加载，逐个验存在、大小与重库归属。
  const preloadOnly = preloadResolved.filter((file) => !staticClosure.has(file));
  let preloadOnlyBytes = 0;
  for (const file of preloadOnly) {
    const size = statSync(assetPath(distDir, file)).size;
    preloadOnlyBytes += size;
    if (size > BUDGET.staticFileBytes) {
      failures.push(`modulepreload 资源 ${file} 大小 ${size} 超过首屏单文件预算 ${BUDGET.staticFileBytes}`);
    }
  }

  // 预算 4：首页 `/` 路由独立分层（按 facadeModuleId/isDynamicEntry 识别路由，不猜文件名）。
  let routeClosure = new Set();
  let routeFile = null;
  let routeFacade = null;
  if (chunkReport) {
    const routeChunk = findRouteChunk(chunkReport, failures);
    if (routeChunk) {
      routeFile = routeChunk.fileName;
      routeFacade = routeChunk.facadeModuleId;
      if (!existsSync(assetPath(distDir, routeFile))) {
        failures.push(`首页路由 chunk 文件不存在: ${routeFile}`);
      } else {
        const result = collectClosure(routeFile, '首页路由静态依赖', chunkReport, distDir);
        routeClosure = result.closure;
        failures.push(...result.failures);
      }
    }
  }
  const routeSizes = largestChunks(routeClosure, distDir);
  const routeBytes = routeSizes.reduce((total, item) => total + item.size, 0);
  const routeMain = routeSizes[0] ?? { file: '', size: 0 };
  const routeOther = routeSizes[1] ?? { file: '', size: 0 };
  if (routeClosure.size > 0) {
    if (routeBytes > BUDGET.routeBytes) {
      failures.push(`首页路由闭包总量 ${routeBytes} 超过预算 ${BUDGET.routeBytes}`);
    }
    if (routeMain.size > BUDGET.routeMainBytes) {
      failures.push(`首页路由主块 ${routeMain.file} 大小 ${routeMain.size} 超过预算 ${BUDGET.routeMainBytes}`);
    }
    if (routeOther.size > BUDGET.routeOtherBytes) {
      failures.push(
        `首页路由其他单块 ${routeOther.file} 大小 ${routeOther.size} 超过预算 ${BUDGET.routeOtherBytes}`,
      );
    }
  }

  // 预算 5：启动语言包预算与路由隔离（按 chunk 内实际包含的语言包模块归属识别）。
  const languages = chunkReport ? readLocaleLanguages(root, failures) : [];
  const startupLocaleShells = [];
  const deferredLocaleChunks = [];
  for (const locale of languages) {
    const shellChunk = chunkReport ? findLocaleChunk(chunkReport, locale, 'shell') : null;
    if (!shellChunk) {
      failures.push(`缺少语言包 shell chunk 或归属不唯一: ${locale}/shell.json`);
    } else {
      const shellFile = shellChunk.fileName;
      const shellSize = fileSize(distDir, shellFile);
      startupLocaleShells.push({ locale, file: shellFile, size: shellSize });
      if (shellSize > BUDGET.startupLocaleBytes) {
        failures.push(`启动语言包 ${locale} shell ${shellFile} 大小 ${shellSize} 超过预算 ${BUDGET.startupLocaleBytes}`);
      }
      if (preloadFiles.has(shellFile)) {
        failures.push(`启动语言包 shell 不应通过 modulepreload 预加载: ${shellFile}`);
      }
    }
    const deferredChunk = chunkReport ? findLocaleChunk(chunkReport, locale, 'deferred') : null;
    if (!deferredChunk) {
      failures.push(`缺少语言包 deferred chunk 或归属不唯一: ${locale}/deferred.json`);
    } else {
      const deferredFile = deferredChunk.fileName;
      deferredLocaleChunks.push(deferredFile);
      if (staticClosure.has(deferredFile)) {
        failures.push(`非聊天语言包 deferred 进入入口静态闭包: ${deferredFile}`);
      }
      if (preloadFiles.has(deferredFile)) {
        failures.push(`非聊天语言包 deferred 被 preload 到首页: ${deferredFile}`);
      }
      if (routeClosure.has(deferredFile)) {
        failures.push(`非聊天语言包 deferred 进入首页路由闭包: ${deferredFile}`);
      }
    }
  }
  const startupLocaleMaxBytes = startupLocaleShells.reduce((max, item) => Math.max(max, item.size), 0);

  // 预算 7：入口首屏与首页路由禁入重库（按 chunk 内实际模块归属判断）。
  const firstScreenChunks = new Set([...staticClosure, ...preloadFiles]);
  for (const file of firstScreenChunks) {
    const chunk = chunkReport?.get(file);
    if (!chunk) {
      continue;
    }
    for (const library of heavyLibrariesInModules(chunk.modules ?? [])) {
      failures.push(`重型模块 ${library} 进入普通聊天首屏: ${file}`);
    }
  }
  for (const file of routeClosure) {
    const chunk = chunkReport?.get(file);
    if (!chunk) {
      continue;
    }
    for (const library of heavyLibrariesInModules(chunk.modules ?? [])) {
      failures.push(`重型模块 ${library} 进入首页路由闭包: ${file}`);
    }
  }

  // 预算 6 & 8：全量业务 JS、preview-runtime 按需静态资产与完整 dist 逻辑字节 / 文件数。
  let jsBytes = 0;
  let jsFiles = 0;
  let previewRuntimeBytes = 0;
  let totalBytes = 0;
  let totalFiles = 0;
  const walk = (dir) => {
    for (const entry of readdirSync(dir)) {
      const full = path.join(dir, entry);
      const st = statSync(full);
      if (st.isDirectory()) {
        walk(full);
      } else {
        totalBytes += st.size;
        totalFiles += 1;
        if (entry.endsWith('.js')) {
          if (path.relative(distDir, full).replaceAll('\\', '/').startsWith('preview-runtime/')) {
            previewRuntimeBytes += st.size;
          } else {
            jsBytes += st.size;
            jsFiles += 1;
          }
        }
      }
    }
  };
  walk(distDir);
  if (jsBytes > BUDGET.totalJsBytes) {
    failures.push(`dist JS 总量 ${jsBytes} B 超过预算 ${BUDGET.totalJsBytes} B`);
  }
  if (jsFiles > BUDGET.totalJsFiles) {
    failures.push(`dist JS 文件数 ${jsFiles} 超过预算 ${BUDGET.totalJsFiles}`);
  }
  if (previewRuntimeBytes > BUDGET.previewRuntimeBytes) {
    failures.push(`preview-runtime 静态资产 ${previewRuntimeBytes} B 超过预算 ${BUDGET.previewRuntimeBytes} B`);
  }
  if (totalBytes > BUDGET.distBytes) {
    failures.push(`完整 dist 逻辑字节 ${totalBytes} B 超过预算 ${BUDGET.distBytes} B`);
  }
  if (totalFiles > BUDGET.distFiles) {
    failures.push(`完整 dist 文件数 ${totalFiles} 超过预算 ${BUDGET.distFiles}`);
  }

  const entrySize = entryFile ? fileSize(distDir, entryFile) : 0;
  return {
    failures,
    summary: {
      entryFile,
      entrySize,
      firstScreenFiles: staticClosure.size,
      firstScreenBytes,
      largestStatic,
      preloadCount: preloadFiles.size,
      preloadOnlyCount: preloadOnly.length,
      preloadOnlyBytes,
      routeFile,
      routeFacade,
      routeFiles: routeClosure.size,
      routeBytes,
      routeMain,
      routeOther,
      startupLocaleMaxBytes,
      startupLocaleShells,
      deferredLocaleChunks,
      jsFiles,
      jsBytes,
      previewRuntimeBytes,
      totalFiles,
      totalBytes,
    },
  };
}

const isMain = process.argv[1] && path.resolve(process.argv[1]) === path.resolve(fileURLToPath(import.meta.url));
if (isMain) {
  const { failures, summary } = analyzeBuild();
  if (failures.length > 0) {
    console.error('[build-budget] 未通过:');
    for (const failure of failures) {
      console.error(`  - ${failure}`);
    }
    process.exit(1);
  }
  if (!summary) {
    process.exit(1);
  }
  const routeLabel = `${summary.routeFile} 闭包 ${summary.routeFiles} 个 JS / ${summary.routeBytes} B` +
    `（主块 ${summary.routeMain.file} ${summary.routeMain.size} B，其他最大 ${summary.routeOther.file} ${summary.routeOther.size} B）`;
  const localeLabel = `${summary.startupLocaleMaxBytes} B` +
    `（${summary.startupLocaleShells.map((item) => `${item.locale} shell ${item.size} B`).join('，')}）`;
  console.log(
    `[build-budget] OK: 入口+静态依赖 ${summary.firstScreenFiles} 个 JS / ${summary.firstScreenBytes} B` +
      `（入口自身 ${summary.entryFile} ${summary.entrySize} B，最大非入口 ${summary.largestStatic.file} ${summary.largestStatic.size} B）；` +
      `首页路由 ${routeLabel}；启动语言包 ${localeLabel}；` +
      `另计 modulepreload ${summary.preloadCount} 个（未在静态闭包内 ${summary.preloadOnlyCount} 个 / ${summary.preloadOnlyBytes} B）；` +
      `dist 业务 JS ${summary.jsFiles} 个 / ${summary.jsBytes} B；preview-runtime ${summary.previewRuntimeBytes} B；` +
      `dist ${summary.totalFiles} 个 / ${summary.totalBytes} B；入口与首页路由重库检查通过`,
  );
}
