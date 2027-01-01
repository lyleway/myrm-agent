// @vitest-environment node
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { existsSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import { analyzeBuild, BUDGET, heavyLibrariesInModules } from '../check-build-budget.mjs';

const STATIC_FILE_LIMIT = 320 * 1024;
const ROUTE_CHUNK = 'assets/page.js';
const LOCALE_SHELL_CHUNK = 'assets/locale-shell-en.js';
const LOCALE_DEFERRED_CHUNK = 'assets/locale-deferred-en.js';

const fixtures: string[] = [];

function fixtureBuild({
  entry = 'console.log("entry");',
  entryImports = [],
  chunks = [],
  extraPreloads = [],
  files = {},
  routeImports = [],
  routeModules = ['/app/src/app/page.tsx'],
  routeFacadeModuleId = '/app/src/app/page.tsx',
  routeDynamicEntry = true,
  includeRoute = true,
  localeShellBytes = 64,
  localeDeferredBytes = 64,
  includeLocaleShell = true,
  includeLocaleDeferred = true,
}: {
  entry?: string | Buffer;
  entryImports?: string[];
  chunks?: Array<{
    fileName: string;
    imports?: string[];
    modules: string[];
    facadeModuleId?: string;
    isDynamicEntry?: boolean;
  }>;
  extraPreloads?: string[];
  files?: Record<string, string | Buffer>;
  routeImports?: string[];
  routeModules?: string[];
  routeFacadeModuleId?: string;
  routeDynamicEntry?: boolean;
  includeRoute?: boolean;
  localeShellBytes?: number;
  localeDeferredBytes?: number;
  includeLocaleShell?: boolean;
  includeLocaleDeferred?: boolean;
}): { root: string; dist: string } {
  const root = mkdtempSync(path.join(os.tmpdir(), 'myrm-build-budget-'));
  fixtures.push(root);
  const dist = path.join(root, 'dist');
  mkdirSync(path.join(dist, 'assets'), { recursive: true });
  mkdirSync(path.join(root, 'node_modules/.cache'), { recursive: true });
  mkdirSync(path.join(root, 'locales/namespaces'), { recursive: true });
  writeFileSync(path.join(root, 'locales/namespaces/manifest.json'), JSON.stringify({ languages: ['en'] }));
  writeFileSync(path.join(dist, 'index.html'), '<script type="module" src="/assets/entry.js"></script>');
  writeFileSync(path.join(dist, 'assets/entry.js'), entry);
  for (const file of extraPreloads) {
    const full = path.join(dist, file);
    if (!existsSync(full)) {
      mkdirSync(path.dirname(full), { recursive: true });
      writeFileSync(full, 'console.log("preload");');
    }
  }
  for (const [file, content] of Object.entries(files)) {
    const full = path.join(dist, file);
    mkdirSync(path.dirname(full), { recursive: true });
    writeFileSync(full, content);
  }
  for (const chunk of chunks) {
    const full = path.join(dist, chunk.fileName);
    if (full === path.join(dist, 'assets/entry.js') || Object.hasOwn(files, chunk.fileName)) {
      continue;
    }
    mkdirSync(path.dirname(full), { recursive: true });
    if (!existsSync(full)) {
      writeFileSync(full, 'console.log("chunk");');
    }
  }
  const localeChunks = [];
  if (includeLocaleShell) {
    mkdirSync(path.dirname(path.join(dist, LOCALE_SHELL_CHUNK)), { recursive: true });
    writeFileSync(path.join(dist, LOCALE_SHELL_CHUNK), Buffer.alloc(localeShellBytes, 120));
    localeChunks.push({
      fileName: LOCALE_SHELL_CHUNK,
      imports: [],
      modules: ['/app/locales/namespaces/en/shell.json'],
    });
  }
  if (includeLocaleDeferred) {
    mkdirSync(path.dirname(path.join(dist, LOCALE_DEFERRED_CHUNK)), { recursive: true });
    writeFileSync(path.join(dist, LOCALE_DEFERRED_CHUNK), Buffer.alloc(localeDeferredBytes, 120));
    localeChunks.push({
      fileName: LOCALE_DEFERRED_CHUNK,
      imports: [],
      modules: ['/app/locales/namespaces/en/deferred.json'],
    });
  }
  if (includeRoute) {
    const routePath = path.join(dist, ROUTE_CHUNK);
    if (!existsSync(routePath)) {
      mkdirSync(path.dirname(routePath), { recursive: true });
      writeFileSync(routePath, 'console.log("page");');
    }
    localeChunks.push({
      fileName: ROUTE_CHUNK,
      imports: routeImports,
      modules: routeModules,
      isDynamicEntry: routeDynamicEntry,
      facadeModuleId: routeFacadeModuleId,
    });
  }
  const reportChunks = [
    {
      fileName: 'assets/entry.js',
      imports: entryImports,
      modules: ['/app/node_modules/react/index.js'],
      isEntry: true,
    },
    ...chunks,
    ...localeChunks,
    ...extraPreloads
      .filter(
        (file) =>
          !chunks.some((chunk) => chunk.fileName === file) &&
          file !== ROUTE_CHUNK &&
          file !== LOCALE_SHELL_CHUNK &&
          file !== LOCALE_DEFERRED_CHUNK,
      )
      .map((file) => ({ fileName: file, imports: [], modules: [] })),
  ];
  writeFileSync(
    path.join(root, 'node_modules/.cache/build-budget-report.json'),
    JSON.stringify({ chunks: reportChunks }),
  );
  const preloadLinks = [
    ...entryImports.map((file) => `<link rel="modulepreload" href="/${file}">`),
    ...extraPreloads.map((file) => `<link rel="modulepreload" href="/${file}">`),
  ].join('\n');
  writeFileSync(
    path.join(dist, 'index.html'),
    `<script type="module" src="/assets/entry.js"></script>\n${preloadLinks}`,
  );
  return { root, dist };
}

afterEach(() => {
  while (fixtures.length > 0) {
    rmSync(fixtures.pop() as string, { recursive: true, force: true });
  }
});

describe('heavyLibrariesInModules', () => {
  it('maps vendored scoped and unscoped packages by their module path', () => {
    expect(heavyLibrariesInModules(['/repo/node_modules/@codemirror/state/dist/index.js'])).toEqual(['CodeMirror']);
    expect(heavyLibrariesInModules(['/repo/node_modules/pdfjs-dist/build/pdf.mjs'])).toEqual(['PDF (pdfjs-dist)']);
    expect(heavyLibrariesInModules(['/repo/node_modules/@xterm/xterm/lib/xterm.js'])).toEqual(['Terminal']);
    expect(heavyLibrariesInModules(['/repo/node_modules/@novnc/novnc/core/rfb.js'])).toEqual(['Remote desktop']);
    expect(heavyLibrariesInModules(['/repo/node_modules/katex/dist/katex.js'])).toEqual(['Math (KaTeX)']);
    expect(heavyLibrariesInModules(['/repo/node_modules/prism-react-renderer/dist/index.js'])).toEqual([
      'Syntax highlighting (Prism)',
    ]);
    expect(heavyLibrariesInModules(['/repo/node_modules/@xyflow/react/dist/esm/index.js'])).toEqual([
      'Graph layout (xyflow/dagre/d3)',
    ]);
    expect(heavyLibrariesInModules(['/repo/node_modules/dompurify/dist/purify.es.mjs'])).toEqual([
      'Media preview sanitizer (DOMPurify)',
    ]);
    expect(heavyLibrariesInModules(['/repo/node_modules/@noble/hashes/sha2.js'])).toEqual(['E2EE crypto (@noble)']);
    expect(heavyLibrariesInModules(['/repo/node_modules/sucrase/dist/index.js'])).toEqual([
      'Preview compiler (sucrase)',
    ]);
    expect(heavyLibrariesInModules(['/repo/node_modules/react/index.js'])).toEqual([]);
  });
});

describe('analyzeBuild budgets', () => {
  it('accepts a small build and accounts entry plus its static closure', () => {
    const { root } = fixtureBuild({
      entryImports: ['assets/shared.js'],
      chunks: [{ fileName: 'assets/shared.js', modules: ['/app/node_modules/react/index.js'] }],
      extraPreloads: ['assets/preloaded.js'],
    });
    const result = analyzeBuild({ root });
    expect(result.failures).toEqual([]);
    expect(result.summary?.firstScreenFiles).toBe(2);
    expect(result.summary?.preloadOnlyCount).toBe(1);
    expect(result.summary?.routeFile).toBe(ROUTE_CHUNK);
    expect(result.summary?.startupLocaleMaxBytes).toBe(64);
  });

  it('rejects an oversized entry file and oversized other static JS', () => {
    const { root } = fixtureBuild({
      entry: Buffer.alloc(BUDGET.entryBytes + 1),
      entryImports: ['assets/big.js'],
      chunks: [{ fileName: 'assets/big.js', modules: ['/app/src/big.ts'] }],
      files: { 'assets/big.js': Buffer.alloc(STATIC_FILE_LIMIT + 1) },
    });
    const { failures } = analyzeBuild({ root });
    expect(failures.some((failure) => failure.includes('入口脚本') && failure.includes('超过预算'))).toBe(true);
    expect(failures.some((failure) => failure.includes('assets/big.js') && failure.includes('单文件预算'))).toBe(true);
  });

  it('rejects heavy libraries by the modules inside a chunk, not its filename', () => {
    const { root } = fixtureBuild({
      entryImports: ['assets/editor-extensions.js', 'assets/pdf-preview.js'],
      chunks: [
        {
          fileName: 'assets/editor-extensions.js',
          modules: ['/app/node_modules/@codemirror/state/dist/index.js'],
        },
        {
          fileName: 'assets/pdf-preview.js',
          modules: ['/app/node_modules/react/index.js'],
        },
      ],
    });
    const { failures } = analyzeBuild({ root });
    expect(failures.some((failure) => failure.includes('CodeMirror') && failure.includes('editor-extensions'))).toBe(true);
    expect(failures.some((failure) => failure.includes('pdf-preview'))).toBe(false);
  });

  it('rejects heavy libraries in preload-only chunks', () => {
    const { root } = fixtureBuild({
      extraPreloads: ['assets/lazy.js'],
      chunks: [
        {
          fileName: 'assets/lazy.js',
          modules: ['/app/node_modules/pdfjs-dist/build/pdf.mjs'],
        },
      ],
    });
    const { failures } = analyzeBuild({ root });
    expect(failures.some((failure) => failure.includes('PDF') && failure.includes('assets/lazy.js'))).toBe(true);
  });

  it('rejects heavy libraries in the home route closure by module ownership', () => {
    const { root } = fixtureBuild({
      routeImports: ['assets/route-graph.js'],
      chunks: [
        {
          fileName: 'assets/route-graph.js',
          modules: ['/app/node_modules/@xyflow/react/dist/esm/index.js'],
        },
      ],
    });
    const { failures } = analyzeBuild({ root });
    expect(
      failures.some(
        (failure) => failure.includes('Graph layout') && failure.includes('首页路由闭包') && failure.includes('route-graph'),
      ),
    ).toBe(true);
  });

  it('fails closed when the home route chunk cannot be identified', () => {
    const { root } = fixtureBuild({ includeRoute: false });
    const { failures } = analyzeBuild({ root });
    expect(failures.some((failure) => failure.includes('首页路由 chunk 识别失败'))).toBe(true);
  });

  it('rejects an oversized home route main chunk', () => {
    const { root } = fixtureBuild({
      routeImports: ['assets/route-main.js'],
      chunks: [{ fileName: 'assets/route-main.js', modules: ['/app/src/route-main.ts'] }],
      files: { 'assets/route-main.js': Buffer.alloc(BUDGET.routeMainBytes + 1) },
    });
    const { failures } = analyzeBuild({ root });
    expect(
      failures.some(
        (failure) => failure.includes('首页路由主块') && failure.includes('route-main') && failure.includes('超过预算'),
      ),
    ).toBe(true);
  });

  it('rejects an oversized non-main home route chunk', () => {
    const { root } = fixtureBuild({
      routeImports: ['assets/route-main.js', 'assets/route-other.js'],
      chunks: [
        { fileName: 'assets/route-main.js', modules: ['/app/src/route-main.ts'] },
        { fileName: 'assets/route-other.js', modules: ['/app/src/route-other.ts'] },
      ],
      files: {
        'assets/route-main.js': Buffer.alloc(500 * 1024),
        'assets/route-other.js': Buffer.alloc(BUDGET.routeOtherBytes + 1),
      },
    });
    const { failures } = analyzeBuild({ root });
    expect(
      failures.some(
        (failure) => failure.includes('首页路由其他单块') && failure.includes('route-other') && failure.includes('超过预算'),
      ),
    ).toBe(true);
  });

  it('rejects an oversized home route closure total', () => {
    const chunkFiles = Array.from({ length: 9 }, (_, index) => `assets/route-part-${index}.js`);
    const { root } = fixtureBuild({
      routeImports: chunkFiles,
      chunks: chunkFiles.map((fileName) => ({ fileName, modules: [`/app/src/${path.basename(fileName)}`] })),
      files: Object.fromEntries(chunkFiles.map((fileName) => [fileName, Buffer.alloc(400 * 1024)])),
    });
    const { failures } = analyzeBuild({ root });
    expect(failures.some((failure) => failure.includes('首页路由闭包总量') && failure.includes('超过预算'))).toBe(true);
  });

  it('enforces the startup locale shell budget and requires both locale bundles', () => {
    const oversized = fixtureBuild({ localeShellBytes: BUDGET.startupLocaleBytes + 1 });
    const oversizedFailures = analyzeBuild({ root: oversized.root }).failures;
    expect(
      oversizedFailures.some(
        (failure) => failure.includes('启动语言包 en shell') && failure.includes('超过预算'),
      ),
    ).toBe(true);

    const missingShell = fixtureBuild({ includeLocaleShell: false });
    expect(analyzeBuild({ root: missingShell.root }).failures.some((failure) => failure.includes('缺少语言包 shell chunk'))).toBe(
      true,
    );

    const missingDeferred = fixtureBuild({ includeLocaleDeferred: false });
    expect(
      analyzeBuild({ root: missingDeferred.root }).failures.some((failure) => failure.includes('缺少语言包 deferred chunk')),
    ).toBe(true);
  });

  it('keeps the deferred locale bundle out of the entry and home route closures', () => {
    const viaEntry = fixtureBuild({ entryImports: [LOCALE_DEFERRED_CHUNK] });
    expect(
      analyzeBuild({ root: viaEntry.root }).failures.some((failure) =>
        failure.includes('非聊天语言包 deferred 进入入口静态闭包'),
      ),
    ).toBe(true);

    const viaRoute = fixtureBuild({ routeImports: [LOCALE_DEFERRED_CHUNK] });
    expect(
      analyzeBuild({ root: viaRoute.root }).failures.some((failure) =>
        failure.includes('非聊天语言包 deferred 进入首页路由闭包'),
      ),
    ).toBe(true);
  });

  it('fails closed when the chunk module report is missing', () => {
    const { root } = fixtureBuild({});
    rmSync(path.join(root, 'node_modules/.cache/build-budget-report.json'));
    const { failures } = analyzeBuild({ root });
    expect(failures.some((failure) => failure.includes('缺少 chunk 模块归属报告'))).toBe(true);
  });

  it('budgets preview-runtime static assets separately from business JS', () => {
    const { root } = fixtureBuild({
      files: { 'preview-runtime/react.js': Buffer.alloc(1024, 120) },
    });
    const accepted = analyzeBuild({ root });
    expect(accepted.failures).toEqual([]);
    expect(accepted.summary?.previewRuntimeBytes).toBe(1024);
    expect(accepted.summary?.jsFiles).toBe(4);
    expect(accepted.summary?.totalFiles).toBe(6);

    const oversized = fixtureBuild({
      files: { 'preview-runtime/react.js': Buffer.alloc(BUDGET.previewRuntimeBytes + 1, 120) },
    });
    const { failures } = analyzeBuild({ root: oversized.root });
    expect(
      failures.some((failure) => failure.includes('preview-runtime 静态资产') && failure.includes('超过预算')),
    ).toBe(true);
  });

  it('enforces dist file count', () => {
    const { root, dist } = fixtureBuild({});
    for (let i = 0; i < BUDGET.distFiles; i++) {
      writeFileSync(path.join(dist, `extra-${i}.txt`), '');
    }
    const { failures } = analyzeBuild({ root });
    expect(failures.some((failure) => failure.includes('完整 dist 文件数'))).toBe(true);
  });
});
