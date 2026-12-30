import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import { describe, expect, it } from 'vitest';

import {
  DEFERRED_NAMESPACES,
  DEFERRED_SETTINGS_SECTIONS,
  LOCALE_NAMESPACES,
  SSR_SHELL_NAMESPACES,
  SSR_SHELL_SETTINGS_SECTIONS,
} from '@/i18n/locale-manifest';
import { mergeMessages } from '@/i18n/merge-messages';
import type { Messages } from '@/i18n/locale-manifest';

const localesRoot = join(process.cwd(), 'locales/namespaces');

function readSettingsSection(locale: string, section: string): Record<string, unknown> {
  return JSON.parse(readFileSync(join(localesRoot, locale, 'settings', `${section}.json`), 'utf-8')) as Record<
    string,
    unknown
  >;
}

describe('locale shell settings', () => {
  it('includes chat-critical defaultModel keys in SSR shell sections', () => {
    expect(SSR_SHELL_SETTINGS_SECTIONS).toContain('title');
    expect(SSR_SHELL_SETTINGS_SECTIONS).toContain('defaultModel');
    expect(SSR_SHELL_SETTINGS_SECTIONS).toContain('modelCapabilities');
    expect(SSR_SHELL_SETTINGS_SECTIONS).toContain('wiki');

    const required = ['primaryModel', 'fallbackSlot', 'notSet', 'searchModels', 'noEnabledModels', 'noMatchingModels'];
    for (const locale of ['zh', 'en'] as const) {
      const defaultModel = readSettingsSection(locale, 'defaultModel');
      for (const key of required) {
        expect(defaultModel[key], `${locale}.defaultModel.${key}`).toBeTruthy();
      }

      const modelCapabilities = readSettingsSection(locale, 'modelCapabilities');
      expect(modelCapabilities.contextWindow, `${locale}.modelCapabilities.contextWindow`).toBeTruthy();
      expect(modelCapabilities.refCost, `${locale}.modelCapabilities.refCost`).toBeTruthy();
    }
  });

  it('keeps shell settings out of deferred sections', () => {
    for (const section of SSR_SHELL_SETTINGS_SECTIONS) {
      expect(DEFERRED_SETTINGS_SECTIONS).not.toContain(section);
    }
  });

  it('splits shell and deferred bundles into disjoint namespace and settings sets', () => {
    const shell = JSON.parse(readFileSync(join(localesRoot, 'en', 'shell.json'), 'utf-8')) as Record<string, unknown>;
    const deferred = JSON.parse(readFileSync(join(localesRoot, 'en', 'deferred.json'), 'utf-8')) as Record<string, unknown>;
    const shellSettings = shell.settings as Record<string, unknown>;
    const deferredSettings = deferred.settings as Record<string, unknown>;

    expect(Object.keys(shell).filter((key) => key !== 'settings').sort()).toEqual([...SSR_SHELL_NAMESPACES].sort());
    expect(Object.keys(deferred).filter((key) => key !== 'settings').sort()).toEqual([...DEFERRED_NAMESPACES].sort());
    expect(new Set([...SSR_SHELL_NAMESPACES, ...DEFERRED_NAMESPACES]).size).toBe(LOCALE_NAMESPACES.length);
    expect(Object.keys(shellSettings).sort()).toEqual([...SSR_SHELL_SETTINGS_SECTIONS].sort());
    expect(Object.keys(deferredSettings).sort()).toEqual([...DEFERRED_SETTINGS_SECTIONS].sort());
  });

  it('merges deferred settings alongside shell settings', () => {
    const shell = {
      chat: { title: 'Chat' },
      settings: {
        menu: { defaultModel: 'Default Model' },
        defaultModel: { searchModels: 'Search models...' },
      },
    } as unknown as Messages;

    const deferred = {
      settings: {
        account: { title: 'Account' },
      },
    } as Partial<Messages>;

    const merged = mergeMessages(shell, deferred);
    expect(merged.settings.defaultModel?.searchModels).toBe('Search models...');
    expect(merged.settings.account?.title).toBe('Account');
  });
});
