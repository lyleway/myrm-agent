import manifest from '../../locales/namespaces/manifest.json';

import type { Locale } from './config';

export type LocaleNamespace = (typeof manifest.namespaces)[number];
export type SettingsSection = keyof Messages['settings'];

/** Full locale messages shape (monolith-equivalent). */
export type Messages = typeof import('#locales/zh.json');

/** Namespaces kept wholly in the deferred bundle (never inlined into the chat shell). */
/**
 * Namespaces that only non-chat pages or deferred panels need. They stay out of the chat boot shell and
 * are loaded with the deferred bundle on non-chat routes (vertical pages, settings, mobile, etc.).
 */
export const DEFERRED_NAMESPACES = [
  'about',
  'adaptiveLayout',
  'batchDirectory',
  'brandStudio',
  'budget',
  'channels',
  'checkpoint',
  'cliAgent',
  'commerceReceipt',
  'connectWizard',
  'dlq',
  'e2ee',
  'error',
  'experimentalFeatures',
  'followUps',
  'health',
  'heartbeat',
  'images',
  'interactiveUI',
  'library',
  'loadout',
  'loginBubble',
  'memoryRecallBoundary',
  'migration',
  'mobile',
  'mobileHub',
  'mobileShell',
  'modelPlaybook',
  'projects',
  'research',
  'runs',
  'scratchpad',
  'securityDashboard',
  'sessionAnalytics',
  'settingsTabs',
  'sharedContextTargetBinding',
  'skeleton',
  'subscriptionPage',
  'videos',
] as const satisfies readonly LocaleNamespace[];

export const LOCALE_NAMESPACES = manifest.namespaces.filter(
  (namespace): namespace is LocaleNamespace => namespace !== 'settings',
);

export const SETTINGS_SECTIONS = manifest.settingsSections as readonly SettingsSection[];

/**
 * Settings sections inlined in SSR shell — used on first paint before deferred fetch.
 * Chat model picker + shared settings helpers must not wait for /api/i18n/deferred.
 */
export const SSR_SHELL_SETTINGS_SECTIONS = [
  'title',
  'menu',
  'defaultModel',
  'modelCapabilities',
  'providerBalance',
  'workingState',
  'sessionAnalytics',
  'language',
  'languageChannelSyncDesc',
  'languageOptions',
  'themeStudio',
  // Chat citations render Wiki claim labels before deferred settings load.
  'wiki',
  // Chat-reachable dialogs and progress steps read these sections without loading the deferred bundle.
  'appearancePanel',
  'integrationCatalog',
  'modelService',
  'plugins',
  'skillOptimization',
  'skills',
  // Chat risk-held refusals render localized rule names and the blocked notice without deferred messages.
  'securityPolicy',
] as const satisfies readonly SettingsSection[];

/** Remaining settings/* sections loaded via /api/i18n/deferred after mount. */
export const DEFERRED_SETTINGS_SECTIONS = SETTINGS_SECTIONS.filter(
  (section): section is SettingsSection => !(SSR_SHELL_SETTINGS_SECTIONS as readonly string[]).includes(section),
);

/** Namespaces whose chat-reachable keys are candidates for the shell bundle; the rest live in deferred. */
export const SSR_SHELL_NAMESPACES = LOCALE_NAMESPACES.filter(
  (namespace): namespace is LocaleNamespace => !(DEFERRED_NAMESPACES as readonly string[]).includes(namespace),
);

export const SUPPORTED_LOCALES = manifest.languages as readonly Locale[];

export function isDeferredNamespace(namespace: string): boolean {
  return (DEFERRED_NAMESPACES as readonly string[]).includes(namespace);
}
