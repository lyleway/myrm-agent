#!/usr/bin/env node
/**
 * 静态构建分层防回退门禁（在 `bun run build` 之后运行）。
 *
 * 预算（硬门禁，按当前实测留防回退余量，不放宽到失去拦截作用）：
 * 1. 入口 + 静态依赖去重集合：≤ 2.5 MiB / ≤ 380 个 JS；
 *    另计 modulepreload 但不在入口静态依赖里的资源（当前为 0，出现时仍验存在与单文件上限）。
 * 2. 入口文件自身：≤ 416 KiB。
 * 3. 其他单个静态 JS：≤ 320 KiB。
 * 4. 全量 JS：≤ 18 MiB / ≤ 1,100 个。
 * 5. 完整 dist（逻辑字节，不按磁盘块）：≤ 22 MiB / ≤ 1,200 个文件。
 * 6. 普通聊天首屏禁入重库：按构建模块归属（chunk 内实际包含的 node_modules 模块）识别
 *    PDF / Office / Pele / CodeMirror / Sandpack / 终端 / 远程桌面，绝不依赖 chunk 文件名正则。
 *
 * 构建模块归属由 vite.config.mts 的 build-budget-report 插件写入 node_modules/.cache/，不进入 dist。
 */
import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const MiB = 1024 * 1024;
export const BUDGET = {
  firstScreenBytes: 2.5 * MiB,
  firstScreenFiles: 380,
  entryBytes: 416 * 1024,
  staticFileBytes: 320 * 1024,
  totalJsBytes: 18 * MiB,
  totalJsFiles: 1100,
  distBytes: 22 * MiB,
  distFiles: 1200,
};

/** 每个重库的归属：node_modules 下的包目录（作用域包保留 @scope/name）。 */
export const HEAVY_LIBRARIES = [
  { label: 'PDF (pdfjs-dist)', packages: ['pdfjs-dist'] },
  { label: 'Office (xlsx/docx/pptx)', packages: ['xlsx', 'docx', 'docx-preview', '@aiden0z/pptx-renderer'] },
  { label: 'Pele', packages: ['pele'] },
  { label: 'CodeMirror', packages: ['@codemirror', '@lezer'] },
  { label: 'Sandpack', packages: ['@codesandbox'] },
  { label: 'Terminal', packages: ['@xterm'] },
  { label: 'Remote desktop', packages: ['@novnc', 'novnc'] },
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

  const staticClosure = new Set();
  const preloadFiles = new Set();

  if (entryFile && entryPath && existsSync(entryPath) && chunkReport) {
    staticClosure.add(entryFile);
    const queue = [entryFile];
    while (queue.length > 0) {
      const file = queue.shift();
      const chunk = chunkReport.get(file);
      if (!chunk) {
        failures.push(`chunk 模块归属报告缺少入口静态依赖: ${file}`);
        continue;
      }
      for (const ref of chunk.imports ?? []) {
        const imported = resolveImportRef(file, ref, distDir);
        if (!imported.endsWith('.js')) {
          continue;
        }
        if (!existsSync(assetPath(distDir, imported))) {
          failures.push(`入口静态依赖文件不存在: ${imported}`);
          continue;
        }
        if (!staticClosure.has(imported)) {
          staticClosure.add(imported);
          queue.push(imported);
        }
      }
    }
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

  // 预算 6：普通聊天首屏禁入重库（按 chunk 内实际模块归属判断）。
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

  // 预算 4：全量 JS 逻辑字节与文件数。
  let jsBytes = 0;
  let jsFiles = 0;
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
          jsBytes += st.size;
          jsFiles += 1;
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

  // 预算 5：完整 dist 逻辑字节与文件数。
  if (totalBytes > BUDGET.distBytes) {
    failures.push(`完整 dist 逻辑字节 ${totalBytes} B 超过预算 ${BUDGET.distBytes} B`);
  }
  if (totalFiles > BUDGET.distFiles) {
    failures.push(`完整 dist 文件数 ${totalFiles} 超过预算 ${BUDGET.distFiles}`);
  }

  const entrySize = entryFile && existsSync(path.join(distDir, entryFile)) ? statSync(path.join(distDir, entryFile)).size : 0;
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
      jsFiles,
      jsBytes,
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
  console.log(
    `[build-budget] OK: 入口+静态依赖 ${summary.firstScreenFiles} 个 JS / ${summary.firstScreenBytes} B` +
      `（入口自身 ${summary.entryFile} ${summary.entrySize} B，最大非入口 ${summary.largestStatic.file} ${summary.largestStatic.size} B）；` +
      `另计 modulepreload ${summary.preloadCount} 个（未在静态闭包内 ${summary.preloadOnlyCount} 个 / ${summary.preloadOnlyBytes} B）；` +
      `dist JS ${summary.jsFiles} 个 / ${summary.jsBytes} B；dist ${summary.totalFiles} 个 / ${summary.totalBytes} B；普通聊天首屏无重库`,
  );
}
