/**
 * [INPUT]
 * - ../constants/reactPreviewConstants::{PREVIEW_BASE_CSS, PREVIEW_TAILWIND_CSS} (POS: 离线预览样式)
 *
 * [OUTPUT]
 * - createPreviewNonce / buildReactPreviewSrcdoc / buildLivePrototypeSrcdoc
 *
 * [POS]
 * 离线预览的 sandbox srcdoc 文档构造：严格 CSP（default-src 'none'、connect-src 'none'、无 unsafe-eval）、
 * no-referrer、仅本地嵌入的运行时与 Tailwind JIT 源码；所有脚本通过 nonce（用户代码经 JSON 数据块 + 本地 Blob）执行。
 */
import { PREVIEW_BASE_CSS, PREVIEW_TAILWIND_CSS } from '../constants/reactPreviewConstants';

function randomHex(bytes: Uint8Array<ArrayBuffer>): string {
  if (typeof crypto !== 'undefined' && typeof crypto.getRandomValues === 'function') {
    crypto.getRandomValues(bytes);
  } else {
    for (let index = 0; index < bytes.length; index += 1) {
      bytes[index] = Math.floor(Math.random() * 256);
    }
  }
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('');
}

export function createPreviewNonce(): string {
  return randomHex(new Uint8Array(new ArrayBuffer(16)));
}

function previewCsp(nonce: string): string {
  return [
    "default-src 'none'",
    `script-src 'nonce-${nonce}' blob:`,
    "style-src 'unsafe-inline'",
    'img-src data: blob:',
    'font-src data:',
    "connect-src 'none'",
    'media-src data: blob:',
    "object-src 'none'",
    "frame-src 'none'",
    "base-uri 'none'",
    "form-action 'none'",
  ].join('; ');
}

function escapeJsonForScript(value: string): string {
  return JSON.stringify(value)
    .replace(/</g, '\\u003c')
    .replace(/\u2028/g, '\\u2028')
    .replace(/\u2029/g, '\\u2029');
}

function previewHead(nonce: string): string {
  return `<meta charset="utf-8" />
<meta http-equiv="Content-Security-Policy" content="${previewCsp(nonce)}" />
<meta name="referrer" content="no-referrer" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<style>${PREVIEW_BASE_CSS}</style>
<style type="text/tailwindcss">${PREVIEW_TAILWIND_CSS}</style>`;
}

export interface ReactPreviewDocumentOptions {
  runtimeSource: string;
  tailwindSource: string;
  compiledCode: string;
  nonce: string;
}

export function buildReactPreviewSrcdoc({
  runtimeSource,
  tailwindSource,
  compiledCode,
  nonce,
}: ReactPreviewDocumentOptions): string {
  const encodedCode = escapeJsonForScript(compiledCode);
  const bootstrap = `
(function () {
  function report(message) {
    try { window.parent.postMessage({ type: 'myrm-preview-error', message: String(message) }, '*'); } catch (_) {}
  }
  var runtime = window.myrmPreviewRuntime;
  if (!runtime) {
    report('Preview runtime failed to load');
    return;
  }
  var node = document.getElementById('myrm-preview-code');
  var source = '';
  try {
    source = JSON.parse(node ? node.textContent || '""' : '""');
  } catch (error) {
    report(error && error.stack ? error.stack : error);
    return;
  }
  var prefix = "(function(){var runtime=window.myrmPreviewRuntime;if(!runtime)throw new Error('Preview runtime missing');var module={exports:{}};var require=runtime.require;try{(function(require,module,exports){";
  var suffix = "\\n})(require,module,module.exports);var App=module.exports&&(module.exports.default||module.exports);if(typeof App!=='function')throw new Error('Preview code does not export a React component');runtime.mount(App);}catch(error){runtime.reportError(error);}})();";
  var url = URL.createObjectURL(new Blob([prefix, source, suffix], { type: 'text/javascript' }));
  var script = document.createElement('script');
  script.src = url;
  script.onload = function () { URL.revokeObjectURL(url); };
  script.onerror = function () { URL.revokeObjectURL(url); report('Failed to load preview code'); };
  document.body.appendChild(script);
})();
`;
  return `<!DOCTYPE html>
<html>
<head>
${previewHead(nonce)}
</head>
<body>
<div id="root"></div>
<script nonce="${nonce}">${runtimeSource}</script>
<script nonce="${nonce}">${tailwindSource}</script>
<script id="myrm-preview-code" type="application/json" nonce="${nonce}">${encodedCode}</script>
<script nonce="${nonce}">${bootstrap}</script>
</body>
</html>`;
}

function annotateInlineScripts(html: string, nonce: string): string {
  return html.replace(/<script\b([^>]*)>/gi, (match, attrs: string) => {
    if (/\bsrc\s*=/i.test(attrs)) {
      return match;
    }
    if (/\bnonce\s*=/i.test(attrs)) {
      return match;
    }
    return `<script${attrs} nonce="${nonce}">`;
  });
}

function injectIntoHead(html: string, addition: string): string {
  if (/<head[^>]*>/i.test(html)) {
    return html.replace(/<head[^>]*>/i, (match) => `${match}\n${addition}`);
  }
  if (/<html[^>]*>/i.test(html)) {
    return html.replace(/<html[^>]*>/i, (match) => `${match}\n<head>\n${addition}\n</head>`);
  }
  return `<head>\n${addition}\n</head>\n${html}`;
}

function injectBeforeBodyEnd(html: string, addition: string): string {
  if (/<\/body>/i.test(html)) {
    return html.replace(/<\/body>/i, `${addition}\n</body>`);
  }
  return `${html}\n${addition}`;
}

export interface LivePrototypeDocumentOptions {
  content: string;
  isAnnotating: boolean;
  tailwindSource: string;
  nonce: string;
}

function buildInspectorScript(isAnnotating: boolean, nonce: string): string {
  return `<script nonce="${nonce}">
  (function() {
    var isAnnotating = ${isAnnotating ? 'true' : 'false'};
    var lastHovered = null;

    window.addEventListener('message', function(event) {
      if (event.data && event.data.type === 'MYRM_SET_ANNOTATING') {
        isAnnotating = !!event.data.enabled;
        if (!isAnnotating && lastHovered) {
          lastHovered.classList.remove('myrm-pick-hover');
          lastHovered = null;
        }
      }
    });

    document.addEventListener('mouseover', function(e) {
      if (!isAnnotating) { return; }
      if (lastHovered && lastHovered !== e.target) {
        lastHovered.classList.remove('myrm-pick-hover');
      }
      lastHovered = e.target;
      if (lastHovered) {
        lastHovered.classList.add('myrm-pick-hover');
      }
    }, true);

    document.addEventListener('mouseout', function(e) {
      if (!isAnnotating) { return; }
      if (e.target && e.target.classList) {
        e.target.classList.remove('myrm-pick-hover');
      }
    }, true);

    document.addEventListener('click', function(e) {
      if (!isAnnotating) { return; }
      e.preventDefault();
      e.stopPropagation();

      var target = e.target;
      var tag = target.tagName.toLowerCase();
      var selector = tag;
      if (target.id) {
        selector = '#' + target.id;
      } else if (target.className && typeof target.className === 'string') {
        var firstClass = target.className.trim().split(/\\s+/)[0];
        if (firstClass && !firstClass.startsWith('myrm-')) {
          selector = '.' + firstClass;
        }
      }

      var rect = target.getBoundingClientRect();
      window.parent.postMessage({
        type: 'MYRM_PROTOTYPE_PICK',
        tag: tag,
        selector: selector,
        rect: {
          x: rect.left,
          y: rect.top,
          width: rect.width,
          height: rect.height
        }
      }, '*');
    }, true);
  })();
</script>`;
}

export function buildLivePrototypeSrcdoc({
  content,
  isAnnotating,
  tailwindSource,
  nonce,
}: LivePrototypeDocumentOptions): string {
  const headAddition = `${previewHead(nonce)}
<script nonce="${nonce}">${tailwindSource}</script>`;
  const inspector = buildInspectorScript(isAnnotating, nonce);
  const raw = content.trim();
  if (/<html[\s\S]*>/i.test(raw)) {
    const withScripts = annotateInlineScripts(raw, nonce);
    const withHead = injectIntoHead(withScripts, headAddition);
    return injectBeforeBodyEnd(withHead, inspector);
  }
  const body = raw || '<div class="p-8 text-center text-slate-400"><p class="text-sm">（暂无交互原型内容，请等待 Agent 生成）</p></div>';
  return `<!DOCTYPE html>
<html>
<head>
${headAddition}
<style>
  body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; margin: 0; padding: 16px; background-color: #ffffff; color: #1e293b; }
  .myrm-pick-hover { outline: 2px dashed #3b82f6 !important; outline-offset: 2px; cursor: crosshair !important; }
</style>
</head>
<body>
${annotateInlineScripts(body, nonce)}
${inspector}
</body>
</html>`;
}
