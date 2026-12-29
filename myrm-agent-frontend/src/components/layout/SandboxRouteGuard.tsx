'use client';

import type { ReactNode } from 'react';
import { Navigate, useLocation } from 'react-router-dom';
import { AUTH_SESSION_COOKIE } from '@/lib/auth-cookie';
import { isAppManifestPath } from '@shared/client-core/app-manifest';
import { isSandboxAuthBuild } from '@/lib/deploy-mode';
import { isSaasPublicPath } from '@/lib/marketing-paths';

function hasAuthSessionCookie(): boolean {
  return document.cookie.split('; ').some((part) => part === `${AUTH_SESSION_COOKIE}=1`);
}

/** Client-side replacement for the Next middleware's sandbox sign-in redirect. */
export default function SandboxRouteGuard({ children }: { children: ReactNode }) {
  const location = useLocation();

  if (!isSandboxAuthBuild()) {
    return children;
  }

  const { pathname } = location;
  if (isSaasPublicPath(pathname) || isAppManifestPath(pathname)) {
    return children;
  }
  if (!hasAuthSessionCookie()) {
    const redirect = pathname === '/' ? '' : `?redirect=${encodeURIComponent(pathname + location.search)}`;
    return <Navigate to={`/auth/login${redirect}`} replace />;
  }
  return children;
}
