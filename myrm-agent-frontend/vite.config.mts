import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import react from '@vitejs/plugin-react';
import { defineConfig, type Plugin } from 'vite';
import { computeLocaleContentVersion } from './scripts/locale-content-version';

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
    },
  };
});
