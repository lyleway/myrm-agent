/**
 * [INPUT]
 * - locales/namespaces/{locale}/<namespace>.json and settings/<section>.json (POS: split locale bundles)
 * - ./locale-manifest (POS: shell/deferred namespace and settings section lists)
 *
 * [OUTPUT]
 * - loadClientShellMessages, loadClientDeferredMessages: lazy client bundle loaders keyed by locale
 * - resolveInitialLocale: cookie/query/navigator locale bootstrap for the SPA entry
 *
 * [POS]
 * Loads messages with Vite's import.meta.glob instead of a server-only message loader and /api/i18n/deferred endpoint: each
 * namespace file as a lazy chunk and the manifest still decides which namespaces belong to first paint.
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

const namespaceModules = import.meta.glob<JsonModule>('../../locales/namespaces/*/*.json');
const settingsModules = import.meta.glob<JsonModule>('../../locales/namespaces/*/settings/*.json');

function namespaceFile(namespace: string): string {
  return namespace !== namespace.toLowerCase() ? `@${namespace}` : namespace;
}

async function readModule(path: string, modules: Record<string, () => Promise<JsonModule>>): Promise<Record<string, unknown>> {
  const loader = modules[path];
  if (!loader) {
    throw new Error(`Missing locale bundle: ${path}`);
  }
  const module = await loader();
  return module.default;
}

async function loadNamespaces(locale: Locale, namespaces: readonly string[]): Promise<Record<string, unknown>> {
  const entries = await Promise.all(
    namespaces.map(async (namespace) => {
      const value = await readModule(`../../locales/namespaces/${locale}/${namespaceFile(namespace)}.json`, namespaceModules);
      return [namespace, value] as const;
    }),
  );
  return Object.fromEntries(entries);
}

async function loadSettings(locale: Locale, sections: readonly SettingsSection[]): Promise<Record<string, unknown>> {
  const entries = await Promise.all(
    sections.map(async (section) => {
      const value = await readModule(`../../locales/namespaces/${locale}/settings/${section}.json`, settingsModules);
      return [section, value] as const;
    }),
  );
  return Object.fromEntries(entries);
}

export async function loadClientShellMessages(locale: Locale): Promise<Messages> {
  const [namespaces, settings] = await Promise.all([
    loadNamespaces(locale, SSR_SHELL_NAMESPACES),
    loadSettings(locale, SSR_SHELL_SETTINGS_SECTIONS),
  ]);
  return { ...namespaces, settings } as Messages;
}

export async function loadClientDeferredMessages(locale: Locale): Promise<Partial<Messages>> {
  const [namespaces, settings] = await Promise.all([
    loadNamespaces(locale, DEFERRED_NAMESPACES),
    loadSettings(locale, DEFERRED_SETTINGS_SECTIONS),
  ]);
  return { ...namespaces, settings } as Partial<Messages>;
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
