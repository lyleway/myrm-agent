/**
 * [INPUT]
 * - react-router-dom hooks (POS: React Router runtime for the SPA)
 *
 * [OUTPUT]
 * - useRouter, usePathname, useSearchParams, useParams, redirect, notFound
 * - routerNavigateFromNextOptions: shared option mapping used by Link and router helpers
 *
 * [POS]
 * Navigation compatibility layer for the Vite SPA. Hooks expose the same shapes components previously consumed from
 * next/navigation, backed by React Router so every client-side route shares one history.
 */

import { useLocation, useNavigate, useParams as useReactRouterParams, useSearchParams as useReactRouterSearchParams } from 'react-router-dom';

export interface NextNavigationOptions {
  scroll?: boolean;
  replace?: boolean;
  state?: unknown;
}

export interface Router {
  push: (href: string, options?: NextNavigationOptions) => void;
  replace: (href: string, options?: NextNavigationOptions) => void;
  back: () => void;
  forward: () => void;
  refresh: () => void;
  prefetch: (href: string) => void;
}

function toNavigateOptions(options?: NextNavigationOptions): { replace: boolean; state: unknown } {
  return { replace: options?.replace ?? false, state: options?.state };
}

export function useRouter(): Router {
  const navigate = useNavigate();
  return {
    push: (href, options) => {
      navigate(href, toNavigateOptions(options));
    },
    replace: (href, options) => {
      navigate(href, { ...toNavigateOptions(options), replace: true });
    },
    back: () => navigate(-1),
    forward: () => navigate(1),
    refresh: () => undefined,
    prefetch: () => undefined,
  };
}

export function usePathname(): string {
  return useLocation().pathname;
}

/** Next's hook returns the query object directly; React Router returns a tuple. */
export function useSearchParams(): URLSearchParams {
  const [searchParams] = useReactRouterSearchParams();
  return searchParams;
}

export function useParams<T extends Record<string, string | undefined> = Record<string, string | undefined>>(): T {
  return useReactRouterParams() as T;
}

export function redirect(_href: string): never {
  throw new Error('redirect() is not supported during client rendering');
}

export function notFound(): never {
  throw new Error('notFound() is not supported during client rendering');
}

export { toNavigateOptions };
export { Navigate } from 'react-router-dom';
