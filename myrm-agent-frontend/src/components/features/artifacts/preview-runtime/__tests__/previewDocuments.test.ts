import { describe, expect, it } from 'vitest';
import {
  buildLivePrototypeSrcdoc,
  buildReactPreviewSrcdoc,
  createPreviewNonce,
} from '../previewDocuments';

describe('createPreviewNonce', () => {
  it('returns distinct non-empty hex nonces', () => {
    const first = createPreviewNonce();
    const second = createPreviewNonce();
    expect(first).toMatch(/^[0-9a-f]{32}$/);
    expect(second).toMatch(/^[0-9a-f]{32}$/);
    expect(first).not.toBe(second);
  });
});

describe('buildReactPreviewSrcdoc', () => {
  const nonce = 'nonce-test-1';
  const srcdoc = buildReactPreviewSrcdoc({
    runtimeSource: 'window.myrmPreviewRuntime = {};',
    tailwindSource: '/* local tailwind browser */',
    compiledCode: 'exports.default = function(){ return null; };</script><script>alert(1)</script>',
    nonce,
  });

  it('enforces strict CSP, no-referrer and a sandbox-safe nonce/blob policy', () => {
    expect(srcdoc).toContain('http-equiv="Content-Security-Policy"');
    expect(srcdoc).toContain("default-src 'none'");
    expect(srcdoc).toContain("connect-src 'none'");
    expect(srcdoc).toContain(`script-src 'nonce-${nonce}' blob:`);
    expect(srcdoc).toContain("style-src 'unsafe-inline'");
    expect(srcdoc).not.toContain('unsafe-eval');
    expect(srcdoc).toContain('name="referrer" content="no-referrer"');
    expect(srcdoc).toContain(`<script nonce="${nonce}">window.myrmPreviewRuntime`);
    expect(srcdoc).toContain(`<script nonce="${nonce}">/* local tailwind browser */</script>`);
    expect(srcdoc).not.toContain('cdn.tailwindcss.com');
    expect(srcdoc).not.toMatch(/https?:\/\//);
  });

  it('escapes user code into a JSON data block instead of interpolating it into a script', () => {
    expect(srcdoc).not.toContain('<script>alert(1)');
    expect(srcdoc).toContain('\\u003c/script>');
    expect(srcdoc).toContain('type="application/json"');
    expect(srcdoc).toContain('URL.createObjectURL(new Blob');
  });

  it('applies the dark theme when isDarkMode is enabled', () => {
    const darkSrcdoc = buildReactPreviewSrcdoc({
      runtimeSource: 'window.myrmPreviewRuntime = {};',
      tailwindSource: '/* local tailwind browser */',
      compiledCode: 'exports.default = function(){ return null; };',
      nonce,
      isDarkMode: true,
    });
    expect(darkSrcdoc).toContain('<html class="dark">');
    expect(darkSrcdoc).toContain('--preview-bg: #0f172a');
    expect(darkSrcdoc).toContain('@custom-variant dark');
  });
});

describe('buildLivePrototypeSrcdoc', () => {
  it('wraps fragments with local Tailwind, strict CSP and inline-safe inspector', () => {
    const doc = buildLivePrototypeSrcdoc({
      content: '<div class="bg-indigo-500/20 grid-cols-5">Card</div>',
      isAnnotating: true,
      tailwindSource: '/* local tailwind */',
    });
    expect(doc).toContain("default-src 'none'");
    expect(doc).toContain("connect-src 'none'");
    expect(doc).toContain("script-src 'unsafe-inline' blob:");
    expect(doc).not.toContain('unsafe-eval');
    expect(doc).toContain('/* local tailwind */');
    expect(doc).not.toContain('cdn.tailwindcss.com');
    expect(doc).toContain('.myrm-pick-hover { outline: 2px dashed #3b82f6 !important;');
    expect(doc).toContain('<script>');
    expect(doc).toContain('var isAnnotating = true;');
  });

  it('injects CSP, pick styles, local Tailwind and inspector into full HTML without rewriting scripts', () => {
    const doc = buildLivePrototypeSrcdoc({
      content: '<html><head><title>x</title></head><body><button onclick="window.x=1">Go</button><script>window.y=2;</script></body></html>',
      isAnnotating: false,
      tailwindSource: '/* local tailwind */',
    });
    expect(doc).toContain("default-src 'none'");
    expect(doc).toContain("script-src 'unsafe-inline' blob:");
    expect(doc).toContain('/* local tailwind */');
    expect(doc).toContain('<button onclick="window.x=1">Go</button>');
    expect(doc).toContain('<script>window.y=2;</script>');
    expect(doc).toContain('.myrm-pick-hover { outline: 2px dashed #3b82f6 !important;');
    expect(doc).not.toContain('cdn.tailwindcss.com');
  });
});
