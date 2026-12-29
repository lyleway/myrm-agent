import { defaultLocale, type Locale } from '@/i18n/config';
import { NEXT_LOCALE_COOKIE_NAME, getClientLocale, parseLocaleQueryParam } from '@/lib/utils/locale';

/** Read the active locale from the cookie the SPA entry writes; unsupported or missing values fall back to zh. */
export function getLocale(): Locale {
  return parseLocaleQueryParam(getClientLocale()) ?? defaultLocale;
}

/** Persist the selected locale cookie so a reload boots the whole shell in the new language. */
export function setLocale(locale: Locale): void {
  document.cookie = `${NEXT_LOCALE_COOKIE_NAME}=${locale}; path=/; max-age=${60 * 60 * 24 * 365}; SameSite=Lax`;
}

export type { Locale };
