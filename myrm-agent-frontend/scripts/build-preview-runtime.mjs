#!/usr/bin/env node
/**
 * Builds the fixed-version offline preview runtime assets into public/preview-runtime/.
 * The assets are generated build artifacts (gitignored) copied into dist by Vite.
 */
import { copyFileSync, existsSync, mkdirSync, readFileSync, renameSync, rmSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { build } from 'vite';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const frontendRoot = path.resolve(__dirname, '..');
const outDir = path.join(frontendRoot, 'public/preview-runtime');
const runtimeEntry = path.join(__dirname, 'preview-runtime/runtime-entry.ts');
const tailwindSource = path.join(
  frontendRoot,
  'node_modules/@tailwindcss/browser/dist/index.global.js',
);

if (!existsSync(tailwindSource)) {
  throw new Error('Missing @tailwindcss/browser; run bun install in myrm-agent-frontend first');
}

mkdirSync(outDir, { recursive: true });
const previousTailwind = path.join(outDir, 'tailwind-browser.js');
let existingTailwind = null;
if (existsSync(previousTailwind)) {
  existingTailwind = readFileSync(previousTailwind);
}

await build({
  configFile: false,
  root: frontendRoot,
  publicDir: false,
  logLevel: 'error',
  mode: 'production',
  define: { 'process.env.NODE_ENV': '"production"' },
  build: {
    outDir,
    emptyOutDir: false,
    minify: true,
    target: 'es2022',
    lib: {
      entry: runtimeEntry,
      name: 'MyrmPreviewRuntime',
      formats: ['iife'],
      fileName: () => 'react-preview-runtime.js',
    },
    rollupOptions: {
      output: {
        inlineDynamicImports: true,
      },
    },
  },
});

const nextTailwind = path.join(outDir, 'tailwind-browser.js.next');
copyFileSync(tailwindSource, nextTailwind);
if (!existingTailwind || !existingTailwind.equals(readFileSync(nextTailwind))) {
  renameSync(nextTailwind, previousTailwind);
} else {
  rmSync(nextTailwind, { force: true });
}
console.log(`wrote ${path.relative(frontendRoot, outDir)}`);
