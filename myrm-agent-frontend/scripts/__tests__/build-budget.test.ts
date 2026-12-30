// @vitest-environment node
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { existsSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import { analyzeBuild, BUDGET, heavyLibrariesInModules } from '../check-build-budget.mjs';

const STATIC_FILE_LIMIT = 320 * 1024;

const fixtures: string[] = [];

function fixtureBuild({
  entry = 'console.log("entry");',
  entryImports = [],
  chunks = [],
  extraPreloads = [],
  files = {},
}: {
  entry?: string | Buffer;
  entryImports?: string[];
  chunks?: Array<{ fileName: string; imports?: string[]; modules: string[] }>;
  extraPreloads?: string[];
  files?: Record<string, string | Buffer>;
}): { root: string; dist: string } {
  const root = mkdtempSync(path.join(os.tmpdir(), 'myrm-build-budget-'));
  fixtures.push(root);
  const dist = path.join(root, 'dist');
  mkdirSync(path.join(dist, 'assets'), { recursive: true });
  mkdirSync(path.join(root, 'node_modules/.cache'), { recursive: true });
  writeFileSync(path.join(dist, 'index.html'), '<script type="module" src="/assets/entry.js"></script>');
  writeFileSync(path.join(dist, 'assets/entry.js'), entry);
  for (const file of extraPreloads) {
    writeFileSync(path.join(dist, file), 'console.log("preload");');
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
  const reportChunks = [
    { fileName: 'assets/entry.js', imports: entryImports, modules: ['/app/node_modules/react/index.js'] },
    ...chunks,
    ...extraPreloads
      .filter((file) => !chunks.some((chunk) => chunk.fileName === file))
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
    expect(heavyLibrariesInModules(['/repo/node_modules/@codesandbox/sandpack-client/a.js'])).toEqual(['Sandpack']);
    expect(heavyLibrariesInModules(['/repo/node_modules/@xterm/xterm/lib/xterm.js'])).toEqual(['Terminal']);
    expect(heavyLibrariesInModules(['/repo/node_modules/@novnc/novnc/core/rfb.js'])).toEqual(['Remote desktop']);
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

  it('fails closed when the chunk module report is missing', () => {
    const { root } = fixtureBuild({});
    rmSync(path.join(root, 'node_modules/.cache/build-budget-report.json'));
    const { failures } = analyzeBuild({ root });
    expect(failures.some((failure) => failure.includes('缺少 chunk 模块归属报告'))).toBe(true);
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
