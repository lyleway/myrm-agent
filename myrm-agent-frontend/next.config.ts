// Dev-only: absorb stdout/stderr write errors (nobody reads the log any more), then enforce the shared pause stamp and
// that dev.ts (the memory supervisor) started this server, before other config side effects.
import { installDevStdioGuard } from './scripts/dev-stdio-guard';
import { enforceSupervisedDev } from './scripts/dev-supervision-gate';
import { enforceFrontendDevNotPaused } from './scripts/frontend-dev-pause-gate';
import { computeLocaleContentVersion } from './scripts/locale-content-version';

if (process.env.NODE_ENV === 'development') {
  const context = 'next dev (next.config load)';
  installDevStdioGuard();
  enforceFrontendDevNotPaused({ context });
  enforceSupervisedDev({ context });
}

import path from 'node:path';
import { fileURLToPath } from 'node:url';

import createNextIntlPlugin from 'next-intl/plugin';
import type { NextConfig } from 'next';
import type { withSentryConfig as sentryConfigWrapper } from '@sentry/nextjs/config';

const withNextIntl = createNextIntlPlugin('./src/i18n/request.ts');

// 检测构建模式：tauri 或 sandbox
// 注意：Tauri 模式现在也使用 standalone，以支持动态路由和 API 路由
const isTauriBuild = process.env.BUILD_MODE === 'tauri';

// Bundle Analyzer (optional, controlled by env var)
const ANALYZE = process.env.ANALYZE === 'true';
let withBundleAnalyzer: ((config: NextConfig) => NextConfig) | null = null;

if (ANALYZE) {
  try {
    withBundleAnalyzer = require('@next/bundle-analyzer')({
      enabled: true,
    });
    console.log('[Build] Bundle analyzer enabled');
  } catch {
    console.warn('[Build] Bundle analyzer enabled but @next/bundle-analyzer not installed.');
  }
}

// Sentry integration (optional, controlled by env var)
const SENTRY_ENABLED = process.env.NEXT_PUBLIC_SENTRY_ENABLED === 'true';
let withSentryConfig: typeof sentryConfigWrapper | null = null;

if (SENTRY_ENABLED) {
  try {
    const { withSentryConfig: _withSentryConfig } =
      require('@sentry/nextjs/config') as typeof import('@sentry/nextjs/config');
    withSentryConfig = _withSentryConfig;
    console.log('[Build] Sentry integration enabled');
  } catch {
    console.warn('[Build] Sentry enabled but @sentry/nextjs not installed. Install with: bun add @sentry/nextjs');
  }
}

const frontendRoot = path.dirname(fileURLToPath(import.meta.url));
const monorepoRoot = path.join(frontendRoot, '..');
const sharedRoot = path.join(monorepoRoot, 'shared');

const nextConfig: NextConfig = {
  env: {
    // Cache key for /api/i18n/deferred so a long browser cache is dropped when translations change.
    NEXT_PUBLIC_LOCALE_VERSION: computeLocaleContentVersion(path.join(frontendRoot, 'locales')),
    // The release this bundle is built for (release workflows export RELEASE_TAG): the first-screen snapshot another
    // build stored is not shown by this one.
    NEXT_PUBLIC_APP_BUILD: process.env.RELEASE_TAG?.trim() || 'dev',
  },
  // The dev server and the production build must not share one output directory: `next build` clears
  // the dist dir, which deletes the running dev server's chunks and leaves it serving HTML whose
  // scripts 404 — the page then never hydrates and every UI test fails on a "healthy" UI.
  // `next dev` therefore writes to `.next-dev`, `next build` keeps `.next` (the desktop release
  // pipeline reads `.next/standalone`).
  distDir: process.env.MYRM_NEXT_DIST_DIR?.trim() || (process.env.NODE_ENV === 'development' ? '.next-dev' : '.next'),
  // Next.js 16.3: explicit cache model + per-route shell prefetch (sidebar chat links, settings tabs).
  // NOTE(LSSS debug): cacheComponents/partialPrefetching temporarily disabled to isolate hydration hang.
  cacheComponents: false,
  partialPrefetching: false,

  outputFileTracingRoot: monorepoRoot,
  outputFileTracingIncludes: {
    '/api/i18n/deferred': ['./locales/namespaces/**/*'],
    // The front door hook is preloaded by the launchers (`node --require`), never imported by the server, so tracing
    // would leave it out of the standalone output.
    '/*': ['./locales/namespaces/**/*', './scripts/front-door-peer-hook.cjs'],
  },

  turbopack: {
    root: monorepoRoot,
    resolveAlias: {
      '#locales': path.join(frontendRoot, 'locales'),
      '@shared': sharedRoot,
    },
  },

  // 避免 Next.js 对 API 代理路径进行 308 trailing slash redirect
  skipTrailingSlashRedirect: true,

  // 所有模式都使用 standalone，在 Tauri 内运行完整的 Next.js 服务器
  output: 'standalone',

  // 生产构建由独立类型检查流程把关，避免 Next 构建阶段重复阻塞。
  typescript: {
    ignoreBuildErrors: true,
  },

  images: {
    // Tauri 模式禁用图片优化（本地运行无需优化）
    unoptimized: isTauriBuild,
    remotePatterns: [
      {
        hostname: 's2.googleusercontent.com',
      },
      {
        hostname: 'lh3.googleusercontent.com',
      },
      {
        hostname: '*.googleusercontent.com',
      },
      {
        hostname: 'localhost',
      },
      {
        hostname: '127.0.0.1',
      },
    ],
  },

  // 仅在生产环境启用严格模式，避免开发模式的双重渲染消耗资源
  reactStrictMode: process.env.NODE_ENV === 'production',

  allowedDevOrigins: ['127.0.0.1', 'localhost'],

  // Disable dev indicators to prevent overlay interference with UI interactions
  devIndicators: false,

  // 优化Turbopack性能
  experimental: {
    // Dev 编译并行度：2 核足够，避免 Activity Monitor 出现 200%+ 占满多核导致风扇狂转
    cpus: process.env.NODE_ENV === 'production' ? 4 : 2,
    // Turbopack 把编译产物缓存到磁盘（.next-dev/dev/cache/turbopack）；关闭时全部模块图
    // 常驻内存（大型应用可涨到 ~4GB），开启后长期会话内存显著下降。
    // Next 16.3 早期版本的 rest panic 复现时，可用 MYRM_DISABLE_TURBOPACK_DISK_CACHE=1 临时关闭。
    turbopackFileSystemCacheForDev: process.env.MYRM_DISABLE_TURBOPACK_DISK_CACHE !== '1',
    // 模块按需导出转换：避免全量解析重型 barrel 文件，大幅减轻 Dev 模式 AST 内存占用
    optimizePackageImports: ['lucide-react', '@phosphor-icons/react', 'hugeicons-react', 'date-fns', 'lodash-es'],
  },

  // Webpack优化配置（当使用Webpack时生效）
  webpack: (config, { isServer }) => {
    config.resolve.alias = {
      ...config.resolve.alias,
      '@': path.join(frontendRoot, 'src'),
      '#locales': path.join(frontendRoot, 'locales'),
      '@shared': sharedRoot,
    };
    if (!isServer) {
      // 分包策略优化
      config.optimization = {
        ...config.optimization,
        splitChunks: {
          chunks: 'all',
          cacheGroups: {
            // React核心库单独分包
            react: {
              test: /[\\/]node_modules[\\/](react|react-dom|scheduler)[\\/]/,
              name: 'react-vendor',
              priority: 40,
              reuseExistingChunk: true,
            },
            // Next.js核心库
            nextjs: {
              test: /[\\/]node_modules[\\/]next[\\/]/,
              name: 'nextjs-vendor',
              priority: 35,
              reuseExistingChunk: true,
            },
            // UI库单独分包
            ui: {
              test: /[\\/]node_modules[\\/](@radix-ui|lucide-react|cmdk)[\\/]/,
              name: 'ui-vendor',
              priority: 30,
              reuseExistingChunk: true,
            },
            // 其他大型库
            libs: {
              test: /[\\/]node_modules[\\/]/,
              name: 'libs-vendor',
              priority: 20,
              minSize: 100000,
              reuseExistingChunk: true,
            },
            // 公共代码
            common: {
              minChunks: 2,
              priority: 10,
              reuseExistingChunk: true,
            },
          },
        },
      };
    }
    return config;
  },

  // API proxy: forward /api/v1/* to the Python FastAPI backend.
  // API_HOST defaults to localhost; set to Docker service name (e.g. "backend") for container builds.
  async redirects() {
    return [
      { source: '/auth/register', destination: '/auth/login', permanent: false },
      { source: '/auth/verify-email', destination: '/auth/login', permanent: false },
      { source: '/chat', destination: '/', permanent: false },
    ];
  },

  async rewrites() {
    const apiHost = process.env.API_HOST || '127.0.0.1';
    // Default matches `uv run run.py` (PORT=8080). WebUI mode (`run.py --webui`) uses 25808 — set API_PORT in .env.local.
    const apiPort = process.env.API_PORT || '8080';
    return [
      {
        source: '/chat/:chatId',
        destination: '/:chatId',
      },
      {
        source: '/api/v1/:path*',
        destination: `http://${apiHost}:${apiPort}/api/v1/:path*`,
      },
      {
        source: '/webui/:path*',
        destination: `http://${apiHost}:${apiPort}/webui/:path*`,
      },
    ];
  },

  // Enable Cross-Origin Isolation for advanced features (SharedArrayBuffer support)
  // Using 'credentialless' instead of 'require-corp' to allow loading external CDN resources
  // in HTML artifact previews while still maintaining cross-origin isolation
  // 注意：Tauri 静态导出模式不支持 headers()
  ...(!isTauriBuild && {
    async headers() {
      return [
        {
          // Apply to all routes
          source: '/:path*',
          headers: [
            {
              key: 'Cross-Origin-Opener-Policy',
              value: 'same-origin',
            },
            {
              key: 'Cross-Origin-Embedder-Policy',
              value: 'credentialless',
            },
          ],
        },
      ];
    },
  }),
};

// Apply config wrappers in order
let finalConfig = withNextIntl(nextConfig);

if (SENTRY_ENABLED && withSentryConfig) {
  finalConfig = withSentryConfig(finalConfig, {
    silent: true,
    sourcemaps: {
      deleteSourcemapsAfterUpload: true,
    },
    bundleSizeOptimizations: {
      excludeDebugStatements: true,
    },
  });
}

if (ANALYZE && withBundleAnalyzer) {
  finalConfig = withBundleAnalyzer(finalConfig);
}

export default finalConfig;
