/**
 * [INPUT]
 * - react-router-dom createBrowserRouter / Navigate / Outlet (POS: SPA routing runtime)
 * - ./**\/page.tsx route modules (POS: lazily loaded page components)
 * - @/i18n/LocalizedProviders (POS: shell-first i18n/provider tree)
 * - @/components/layout/NotFoundPage / SandboxRouteGuard / PetOverlayLayout
 *
 * [OUTPUT]
 * - createAppRouter(locale, shellMessages): browser router with every application route and redirect
 *
 * [POS]
 * Single SPA route table mapping URL paths to lazily loaded page modules with redirects and a not-found fallback.
 */

import type { ComponentType } from 'react';
import { createBrowserRouter, Navigate, Outlet, useParams, type RouteObject } from 'react-router-dom';
import type { Locale } from '@/i18n/config';
import type { Messages } from '@/i18n/locale-manifest';
import { LocalizedProviders } from '@/i18n/LocalizedProviders';
import NotFoundPage from '@/components/layout/NotFoundPage';
import SandboxRouteGuard from '@/components/layout/SandboxRouteGuard';
import PetOverlayLayout from './pet-overlay/layout';

type PageModule = { default: ComponentType };

function lazyPage(loader: () => Promise<PageModule>): Pick<RouteObject, 'lazy'> {
  return {
    lazy: async () => {
      const module = await loader();
      return { Component: module.default };
    },
  };
}

function LegacyChatRedirect() {
  const { chatId } = useParams<{ chatId: string }>();
  return <Navigate to={`/${chatId ?? ''}`} replace />;
}

export function createAppRouter(locale: Locale, shellMessages: Messages) {
  return createBrowserRouter([
    {
      element: (
        <SandboxRouteGuard>
          <LocalizedProviders locale={locale} shellMessages={shellMessages}>
            <Outlet />
          </LocalizedProviders>
        </SandboxRouteGuard>
      ),
      children: [
        { index: true, handle: { localeChat: true }, ...lazyPage(() => import('./page')) },
        { path: 'apps/:artifactId', ...lazyPage(() => import('./apps/[artifactId]/page')) },
        { path: 'artifacts', ...lazyPage(() => import('./artifacts/page')) },
        { path: 'audit', ...lazyPage(() => import('./audit/page')) },
        { path: 'auth/login', ...lazyPage(() => import('./auth/login/page')) },
        { path: 'auth/setup', ...lazyPage(() => import('./auth/setup/page')) },
        { path: 'auth/oauth/callback', ...lazyPage(() => import('./auth/oauth/callback/page')) },
        { path: 'auth/register', element: <Navigate to="/auth/login" replace /> },
        { path: 'auth/verify-email', element: <Navigate to="/auth/login" replace /> },
        { path: 'batch-directories', ...lazyPage(() => import('./batch-directories/page')) },
        { path: 'batch-directories/:projectId', ...lazyPage(() => import('./batch-directories/[projectId]/page')) },
        { path: 'brain', ...lazyPage(() => import('./brain/page')) },
        { path: 'chat', element: <Navigate to="/" replace /> },
        { path: 'chat/:chatId', element: <LegacyChatRedirect /> },
        { path: 'eval-lab', ...lazyPage(() => import('./eval-lab/page')) },
        { path: 'growth', element: <Navigate to="/journey" replace /> },
        { path: 'health', ...lazyPage(() => import('./health/page')) },
        { path: 'intent/*', ...lazyPage(() => import('./intent/[...segments]/page')) },
        { path: 'journey', ...lazyPage(() => import('./journey/page')) },
        { path: 'library', ...lazyPage(() => import('./library/page')) },
        { path: 'mobile', ...lazyPage(() => import('./mobile/page')) },
        { path: 'mobile/status/:chatId', ...lazyPage(() => import('./mobile/status/[chatId]/page')) },
        { path: 'mobile/takeover/:chatId', ...lazyPage(() => import('./mobile/takeover/[chatId]/page')) },
        { path: 'payment/cancel', ...lazyPage(() => import('./payment/cancel/page')) },
        { path: 'payment/success', ...lazyPage(() => import('./payment/success/page')) },
        {
          path: 'pet-overlay',
          element: <PetOverlayLayout />,
          children: [{ index: true, ...lazyPage(() => import('./pet-overlay/page')) }],
        },
        { path: 'pricing', ...lazyPage(() => import('./pricing/page')) },
        { path: 'projects', ...lazyPage(() => import('./projects/page')) },
        { path: 'research', ...lazyPage(() => import('./research/page')) },
        { path: 'runs', ...lazyPage(() => import('./runs/page')) },
        { path: 'security', ...lazyPage(() => import('./security/page')) },
        { path: 'settings', element: <Navigate to="/settings/account" replace /> },
        { path: 'settings/:tab', ...lazyPage(() => import('./settings/[tab]/page')) },
        { path: 'subscription', ...lazyPage(() => import('./subscription/page')) },
        { path: 'work', ...lazyPage(() => import('./work/page')) },
        { path: 'workspace', element: <Navigate to="/work" replace /> },
        { path: ':chatId', handle: { localeChat: true }, ...lazyPage(() => import('./[chatId]/page')) },
        { path: '*', element: <NotFoundPage /> },
      ],
    },
  ]);
}
