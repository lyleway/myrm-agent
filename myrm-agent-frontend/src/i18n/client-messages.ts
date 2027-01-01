/**
 * [INPUT]
 * - locales/namespaces/{locale}/shell.json and deferred.json (POS: aggregated locale bundles)
 * - scripts/split-locale-namespaces.mjs (POS: 生成聚合的 shell/deferred 每语言两包)
 *
 * [OUTPUT]
 * - loadClientShellMessages, loadClientDeferredMessages: 每语言 shell/deferred 两个懒加载客户端包
 * - resolveInitialLocale: cookie/query/navigator locale bootstrap for the SPA entry
 *
 * [POS]
 * Loads the two aggregated JSON bundles per locale: shell for first paint and deferred for post-mount, so the
 * build emits two chunks per locale instead of one chunk per namespace file.
 */

import { defaultLocale, locales, type Locale } from './config';
import {
  DEFERRED_NAMESPACES,
  DEFERRED_SETTINGS_SECTIONS,
  SSR_SHELL_NAMESPACES,
  SSR_SHELL_SETTINGS_SECTIONS,
  type Messages,
  type SettingsSection,
} from './locale-manifest';
import {
  MYRM_LOCALE_COOKIE_NAME,
  getClientLocale,
  negotiateLocale,
  parseLocaleQueryParam,
} from '@/lib/utils/locale';

type JsonModule = { default: Record<string, unknown> };

const shellModules = import.meta.glob<JsonModule>('../../locales/namespaces/*/shell.json');
const deferredModules = import.meta.glob<JsonModule>('../../locales/namespaces/*/deferred.json');

async function readBundle(locale: Locale, bundle: 'shell' | 'deferred'): Promise<Record<string, unknown>> {
  const path = `../../locales/namespaces/${locale}/${bundle}.json`;
  const modules = bundle === 'shell' ? shellModules : deferredModules;
  const loader = modules[path];
  if (!loader) {
    throw new Error(`Missing locale bundle: ${path}`);
  }
  const module = await loader();
  return module.default;
}

export async function loadClientShellMessages(locale: Locale): Promise<Messages> {
  return (await readBundle(locale, 'shell')) as Messages;
}

export async function loadClientDeferredMessages(locale: Locale): Promise<Partial<Messages>> {
  return (await readBundle(locale, 'deferred')) as Partial<Messages>;
}

const LOCALE_COOKIE_MAX_AGE_SECONDS = 60 * 60 * 24 * 365;

function writeLocaleCookie(locale: Locale): void {
  document.cookie = `${MYRM_LOCALE_COOKIE_NAME}=${locale}; path=/; max-age=${LOCALE_COOKIE_MAX_AGE_SECONDS}; SameSite=Lax`;
}

/**
 * Resolve the SPA locale before first render: honor `?locale=` (and clear it from the address), then a stored
 * cookie, then the browser languages, and persist the result when the cookie was missing or stale.
 */
export function resolveInitialLocale(): Locale {
  const url = new URL(window.location.href);
  const queryLocale = parseLocaleQueryParam(url.searchParams.get('locale'));
  if (queryLocale) {
    writeLocaleCookie(queryLocale);
    url.searchParams.delete('locale');
    window.history.replaceState(window.history.state, '', `${url.pathname}${url.search}${url.hash}`);
    return queryLocale;
  }

  const cookieLocale = parseLocaleQueryParam(getClientLocale());
  if (cookieLocale) {
    return cookieLocale;
  }

  const detected = parseLocaleQueryParam(negotiateLocale(navigator.languages?.join(',') ?? navigator.language ?? null));
  const locale = detected ?? defaultLocale;
  writeLocaleCookie(locale);
  return locales.includes(locale) ? locale : defaultLocale;
}

export { writeLocaleCookie };
