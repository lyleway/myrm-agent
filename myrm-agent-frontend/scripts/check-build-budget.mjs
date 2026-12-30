#!/usr/bin/env node
/**
 * 静态构建预算与首屏泄漏门禁（在 bun run build 之后运行）。
 * 校验 dist/index.html 的 modulepreload 集合：全部文件存在、总量与单文件受预算约束、不得出现重型渲染器；
 * 再沿入口脚本的静态 import 走一遍入口静态依赖图，确认没有重型依赖或超预算 chunk 混入首屏。
 */
import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs';
import path from 'node:path';

const root = process.cwd();
const distDir = path.join(root, 'dist');
const indexHtml = path.join(distDir, 'index.html');
if (!existsSync(indexHtml)) {
  console.error('[build-budget] dist/index.html 不存在，请先执行 bun run build');
  process.exit(1);
}

const MAX_MODULEPRELOAD_BYTES = 3.5 * 1024 * 1024;
const MAX_SINGLE_PRELOAD_BYTES = 320 * 1024;
const MAX_TOTAL_JS_BYTES = 45 * 1024 * 1024;
const MAX_JS_FILES = 1200;
const HEAVY_CHUNK = /(univer|monaco|sandpack|mermaid|pdf|office|docx|xlsx|pptx|recharts|framer|spreadsheet|excel)/i;

const html = readFileSync(indexHtml, 'utf8');
const preloadHrefs = [...html.matchAll(/<link[^>]+rel="modulepreload"[^>]*href="([^"]+)"/g)].map((m) => m[1]);
const entryMatch = html.match(/<script[^>]+type="module"[^>]+src="([^"]+)"/);
const failures = [];

function assetPath(href) {
  return path.join(distDir, href.replace(/^\//, ''));
}

function walkStaticImports(file, seen = new Set()) {
  if (seen.has(file) || !existsSync(file)) {
    return seen;
  }
  seen.add(file);
  const code = readFileSync(file, 'utf8');
  for (const match of code.matchAll(/(?:from|import)\s*["'](\.\/[^"']+\.js)["']/g)) {
    walkStaticImports(path.resolve(path.dirname(file), match[1]), seen);
  }
  return seen;
}

let preloadBytes = 0;
let largest = { size: 0, href: '' };
for (const href of preloadHrefs) {
  const file = assetPath(href);
  if (!existsSync(file)) {
    failures.push(`modulepreload 文件不存在: ${href}`);
    continue;
  }
  const size = statSync(file).size;
  preloadBytes += size;
  if (size > largest.size) largest = { size, href };
  if (size > 16 * 1024 && HEAVY_CHUNK.test(path.basename(file))) {
    failures.push(`重型渲染器进入 modulepreload 首屏: ${href}`);
  }
}
if (preloadBytes > MAX_MODULEPRELOAD_BYTES) {
  failures.push(`modulepreload 总量 ${preloadBytes} 超过预算 ${MAX_MODULEPRELOAD_BYTES}`);
}
if (largest.size > MAX_SINGLE_PRELOAD_BYTES) {
  failures.push(`单个 modulepreload ${largest.href} 大小 ${largest.size} 超过预算 ${MAX_SINGLE_PRELOAD_BYTES}`);
}

if (!entryMatch) {
  failures.push('index.html 缺少 module 入口脚本');
} else {
  const entryFile = assetPath(entryMatch[1]);
  if (!existsSync(entryFile)) {
    failures.push(`入口脚本不存在: ${entryMatch[1]}`);
  } else {
    for (const file of walkStaticImports(entryFile)) {
      if (file === entryFile) {
        continue;
      }
      const size = statSync(file).size;
      if (size > 16 * 1024 && HEAVY_CHUNK.test(path.basename(file))) {
        failures.push(`入口静态依赖图包含重型模块: ${path.relative(distDir, file)}`);
      }
      if (size > MAX_SINGLE_PRELOAD_BYTES) {
        failures.push(`入口静态依赖 ${path.relative(distDir, file)} 大小 ${size} 超过预算 ${MAX_SINGLE_PRELOAD_BYTES}`);
      }
    }
  }
}

let jsBytes = 0;
let jsCount = 0;
function sumJs(dir) {
  for (const entry of readdirSync(dir)) {
    const full = path.join(dir, entry);
    const st = statSync(full);
    if (st.isDirectory()) {
      sumJs(full);
    } else if (entry.endsWith('.js')) {
      jsBytes += st.size;
      jsCount += 1;
    }
  }
}
sumJs(distDir);
if (jsBytes > MAX_TOTAL_JS_BYTES) {
  failures.push(`dist JS 总量 ${jsBytes} 超过预算 ${MAX_TOTAL_JS_BYTES}`);
}
if (jsCount > MAX_JS_FILES) {
  failures.push(`dist JS 文件数 ${jsCount} 超过预算 ${MAX_JS_FILES}`);
}

if (failures.length > 0) {
  console.error('[build-budget] 未通过:');
  for (const failure of failures) {
    console.error(`  - ${failure}`);
  }
  process.exit(1);
}
console.log(
  `[build-budget] OK: modulepreload ${preloadHrefs.length} 个 / ${preloadBytes} B，最大 ${largest.href} (${largest.size} B)；dist JS ${jsCount} 个 / ${jsBytes} B`,
);
