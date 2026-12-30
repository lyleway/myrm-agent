import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import react from '@vitejs/plugin-react';
import { defineConfig, type Plugin } from 'vite';
import { computeLocaleContentVersion } from './scripts/locale-content-version';
import { SSR_SHELL_NAMESPACES, SSR_SHELL_SETTINGS_SECTIONS } from './src/i18n/locale-manifest';

const frontendRoot = path.dirname(fileURLToPath(import.meta.url));
const monorepoRoot = path.join(frontendRoot, '..');
const sharedRoot = path.join(monorepoRoot, 'shared');

function publicEnvDefine(): Record<string, string> {
  const values: Record<string, string | undefined> = {
    ...(process.env as Record<string, string | undefined>),
    VITE_LOCALE_VERSION: computeLocaleContentVersion(path.join(frontendRoot, 'locales')),
    VITE_APP_BUILD: process.env.RELEASE_TAG?.trim() || 'dev',
  };
  const define: Record<string, string> = {};
  for (const [key, value] of Object.entries(values)) {
    if (key.startsWith('VITE_')) {
      define[`process.env.${key}`] = value === undefined ? 'undefined' : JSON.stringify(value);
    }
  }
  return define;
}

/** Dev-only endpoint and head script for the E2E runtime bootstrap (absent from production builds). */
function e2eRuntimeBootstrapPlugin(): Plugin {
  return {
    name: 'myrm-e2e-runtime-bootstrap',
    apply: 'serve',
    transformIndexHtml() {
      return [
        {
          tag: 'script',
          attrs: { id: 'e2e-runtime-bootstrap', src: '/e2e-runtime-bootstrap.js' },
          injectTo: 'head-prepend',
        },
      ];
    },
    configureServer(server) {
      server.middlewares.use('/e2e-runtime-bootstrap.js', (req, res, next) => {
        if (req.method !== 'GET') {
          next();
          return;
        }
        const file = path.join(frontendRoot, 'src/components/dev/e2e-runtime-bootstrap.js');
        readFile(file, 'utf-8')
          .then((script) => {
            res.statusCode = 200;
            res.setHeader('Content-Type', 'text/javascript; charset=utf-8');
            res.setHeader('Cache-Control', 'no-store');
            res.end(script);
          })
          .catch(next);
      });
    },
  };
}

function manualChunks(id: string): string | undefined {
  if (!id.includes('node_modules')) {
    if (id.includes('/locales/namespaces/')) {
      const match = id.match(/locales\/namespaces\/([^/]+)\/(?:settings\/)?([^/]+)\.json$/);
      if (!match) {
        return undefined;
      }
      const [, locale, filename] = match;
      const isSettings = id.includes('/settings/');
      const key = isSettings ? filename : filename.replace(/^@/, '');
      const shellSet: ReadonlySet<string> = isSettings
        ? new Set(SSR_SHELL_SETTINGS_SECTIONS)
        : new Set(SSR_SHELL_NAMESPACES);
      return shellSet.has(key) ? `locale-shell-${locale}` : `locale-deferred-${locale}`;
    }
    return undefined;
  }
  if (id.includes('/monaco-editor/') || id.includes('/@monaco-editor/')) {
    return 'monaco';
  }
  if (id.includes('/@univerjs/')) {
    return 'univer';
  }
  if (id.includes('/@codesandbox/')) {
    return 'sandpack';
  }
  if (id.includes('/mermaid/') || id.includes('/dagre-d3-es/')) {
    return 'mermaid';
  }
  if (id.includes('/react-pdf/') || id.includes('/pdfjs-dist/')) {
    return 'pdf';
  }
  if (
    id.includes('/xlsx/') ||
    id.includes('/docx/') ||
    id.includes('/docx-preview/') ||
    id.includes('/@aiden0z/pptx-renderer/')
  ) {
    return 'office';
  }
  if (id.includes('/react-force-graph-2d/') || id.includes('/force-graph/')) {
    return 'graph';
  }
  if (id.includes('/@xyflow/')) {
    return 'flow';
  }
  if (id.includes('/prismjs/') || id.includes('/prism-react-renderer/')) {
    return 'syntax';
  }
  if (id.includes('/react-router') || id.includes('/cookie/') || id.includes('/set-cookie-parser/')) {
    return 'router';
  }
  if (
    id.includes('/react/') ||
    id.includes('/react-dom/') ||
    id.includes('/scheduler/')
  ) {
    return 'react';
  }
  return undefined;
}

export default defineConfig(({ mode }) => {
  const isTest = mode === 'test' || Boolean(process.env.VITEST);
  const apiHost = process.env.API_HOST || '127.0.0.1';
  const apiPort = process.env.API_PORT || '8080';
  const backend = `http://${apiHost}:${apiPort}`;

  return {
    plugins: [react(), e2eRuntimeBootstrapPlugin()],
    resolve: {
      alias: {
        '@': path.join(frontendRoot, 'src'),
        '#locales': path.join(frontendRoot, 'locales'),
        '@shared': sharedRoot,
      },
    },
    define: isTest ? {} : publicEnvDefine(),
    server: {
      host: '127.0.0.1',
      port: Number(process.env.MYRM_FRONTEND_PORT || 3000),
      proxy: {
        '/api/v1': backend,
        '/webui': backend,
      },
      fs: {
        allow: [frontendRoot, sharedRoot],
      },
    },
    build: {
      outDir: 'dist',
      emptyOutDir: true,
      target: 'es2022',
      rollupOptions: {
        output: {
          manualChunks,
        },
      },
    },
  };
});
