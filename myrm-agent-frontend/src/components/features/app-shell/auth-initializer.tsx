'use client';

/**
 * 认证状态初始化组件
 *
 * 在应用顶层挂载，自动处理：
 * 1. 初始化认证状态（按部署模式分发）
 * 2. 处理 OAuth 回调（Sandbox 模式）
 * 3. 全局 401 拦截：API 请求返回 401 时自动重定向到 /auth/login，登录后回到当前页面（配对手机的遥控面除外：
 *    它凭配对令牌而非密码访问，壳层后台请求落在令牌范围之外，它们的 401 不表示手机已登出）
 * 4. Tauri Remote 模式首次 setup 自动跳转
 * 5. 其他标签页登录、登出或换号：本页内存里的状态（配置缓存、各 store、未发出的编辑）属于加载时的账号，令牌却按
 *    请求读取，继续运行会让旧账号的状态带着新账号的令牌发出去，所以整页重载
 *
 * 部署模式：
 * - 本地模式（Tauri/Local）：自动登录 local_user，无需 OAuth
 * - Sandbox 模式：必须 OAuth 登录
 */

import { useEffect, useRef } from 'react';
import { usePathname } from 'next/navigation';
import useAuthStore from '@/store/useAuthStore';
import AuthCallback from './auth-callback';
import {
  isTauriRuntime,
  isLocalMode,
  shouldRedirectToLoginOnAuthFailure,
  isRemoteGatewayActive,
} from '@/lib/deploy-mode';
import { buildAuthLoginPathForPage } from '@/lib/auth-redirect';
import { clearAuthToken, onAuthTokenChangedElsewhere } from '@/lib/guest';
import { isMobileRemoteSurface } from '@/lib/mobileRemote';

const AUTH_PATHS = ['/auth/login', '/auth/setup', '/auth/oauth/callback'];

function isAuthPage(): boolean {
  if (typeof window === 'undefined') {
    return false;
  }
  return AUTH_PATHS.some((p) => window.location.pathname.startsWith(p));
}

/**
 * 安装全局 fetch 拦截器。
 * 检测 API 请求的 401 响应，自动重定向到 /auth/login。
 * 对本地模式（Tauri/Local 非 Remote）无副作用（后端不会返回 401）。
 */
function installFetchInterceptor(): () => void {
  const originalFetch = window.fetch;
  let redirecting = false;

  window.fetch = async function interceptedFetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
    const response = await originalFetch.call(window, input, init);

    if (
      response.status === 401 &&
      shouldRedirectToLoginOnAuthFailure('unauthenticated', { pairedPhoneSurface: isMobileRemoteSurface() }) &&
      !redirecting &&
      !isAuthPage()
    ) {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/') && !url.includes('/api/proxy-models')) {
        redirecting = true;
        clearAuthToken();
        window.location.href = buildAuthLoginPathForPage(window.location);
      }
    }

    return response;
  };

  return () => {
    window.fetch = originalFetch;
  };
}

/**
 * In Tauri Remote mode, check if admin setup is needed.
 * If no admin exists, retrieve the setup token from Tauri and redirect.
 */
async function handleTauriRemoteSetup(): Promise<void> {
  if (!isTauriRuntime() || isAuthPage()) {
    return;
  }

  try {
    const { getWebuiUrl } = await import('@/lib/api');
    const res = await fetch(getWebuiUrl('/auth/status'), { credentials: 'include' });
    if (!res.ok) {
      return;
    }

    const status = await res.json();
    if (status.is_setup_done || status.is_authenticated) {
      return;
    }

    const { invoke } = await import('@tauri-apps/api/core');
    const token: string | null = await invoke('get_setup_token');
    if (token) {
      window.location.href = `/auth/setup?token=${encodeURIComponent(token)}`;
    }
  } catch {
    // Non-Tauri or backend not ready — silently ignore
  }
}

function isDedicatedAuthRoute(pathname: string | null): boolean {
  if (!pathname) {
    return false;
  }
  return pathname.startsWith('/auth/oauth/callback');
}

export default function AuthInitializer() {
  const pathname = usePathname();
  const { isInitialized, initAuth, initTauriLocalUser } = useAuthStore();
  const localMode = isLocalMode();
  const interceptorInstalledRef = useRef(false);

  useEffect(() => {
    if (isInitialized) {
      return;
    }

    if (localMode && !isRemoteGatewayActive()) {
      initTauriLocalUser();
    } else {
      initAuth();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [localMode, isInitialized]);

  useEffect(() => {
    if (interceptorInstalledRef.current) {
      return;
    }
    interceptorInstalledRef.current = true;

    const cleanup = installFetchInterceptor();

    handleTauriRemoteSetup();

    return () => {
      cleanup();
      interceptorInstalledRef.current = false;
    };
  }, []);

  useEffect(() => onAuthTokenChangedElsewhere(() => window.location.reload()), []);

  if (localMode || isDedicatedAuthRoute(pathname)) {
    return null;
  }

  return <AuthCallback />;
}
