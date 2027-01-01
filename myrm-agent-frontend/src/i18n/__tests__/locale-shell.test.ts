import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import { describe, expect, it } from 'vitest';

import {
  DEFERRED_NAMESPACES,
  DEFERRED_SETTINGS_SECTIONS,
  SSR_SHELL_NAMESPACES,
  SSR_SHELL_SETTINGS_SECTIONS,
} from '@/i18n/locale-manifest';
import { mergeMessages } from '@/i18n/merge-messages';
import type { Messages } from '@/i18n/locale-manifest';

const localesRoot = join(process.cwd(), 'locales/namespaces');
const monolithRoot = join(process.cwd(), 'locales');

function readSettingsSection(locale: string, section: string): Record<string, unknown> {
  return JSON.parse(readFileSync(join(localesRoot, locale, 'settings', `${section}.json`), 'utf-8')) as Record<
    string,
    unknown
  >;
}

function readJson<T>(path: string): T {
  return JSON.parse(readFileSync(path, 'utf-8')) as T;
}

function collectLeafPaths(node: unknown, prefix = ''): string[] {
  if (node !== null && typeof node === 'object' && !Array.isArray(node)) {
    const entries = Object.entries(node as Record<string, unknown>);
    if (entries.length === 0 && prefix) {
      return [prefix];
    }
    return entries.flatMap(([key, value]) => collectLeafPaths(value, prefix ? `${prefix}.${key}` : key));
  }
  return prefix ? [prefix] : [];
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

  it('splits locale bundles per key and reconstructs every locale leaf by deep merge', () => {
    for (const locale of ['en', 'zh'] as const) {
      const full = readJson<Record<string, unknown>>(join(monolithRoot, `${locale}.json`));
      const shell = readJson<Record<string, unknown>>(join(localesRoot, locale, 'shell.json'));
      const deferred = readJson<Record<string, unknown>>(join(localesRoot, locale, 'deferred.json'));

      const merged = mergeMessages(shell as unknown as Messages, deferred as unknown as Partial<Messages>);
      expect(merged).toEqual(full);

      const shellLeaves = new Set(collectLeafPaths(shell));
      const deferredLeaves = new Set(collectLeafPaths(deferred));
      expect([...shellLeaves].filter((path) => deferredLeaves.has(path))).toEqual([]);
      expect(shellLeaves.size + deferredLeaves.size).toBe(collectLeafPaths(full).length);
      expect((shell as Record<string, unknown>).humanize).toEqual((full as Record<string, unknown>).humanize);

      for (const namespace of DEFERRED_NAMESPACES) {
        expect(shell[namespace], `${locale} shell should not inline deferred namespace ${namespace}`).toBeUndefined();
      }
      for (const section of DEFERRED_SETTINGS_SECTIONS) {
        expect(
          (shell.settings as Record<string, unknown>)[section],
          `${locale} shell should not inline deferred settings section ${section}`,
        ).toBeUndefined();
      }
    }
  });

  it('keeps the chat-critical keys in shell while moving non-chat keys to deferred', () => {
    const shell = readJson<Record<string, unknown>>(join(localesRoot, 'en', 'shell.json'));
    const deferred = readJson<Record<string, unknown>>(join(localesRoot, 'en', 'deferred.json'));
    const shellLeaves = new Set(collectLeafPaths(shell));
    const deferredLeaves = new Set(collectLeafPaths(deferred));

    for (const key of [
      'growthDashboard.title',
      'kanban.chatTaskCreatedTitle',
      'evalLab.saveFromChatTitle',
      'memory.conflict.chatBannerTitle',
      'memory.types.profile',
      'subagentDashboard.sortSpawn',
      'settings.wiki.title',
      'humanize.progress.shell',
      'humanize.approval.mcp',
      'humanize.ask.browser_generic',
      'notifications.messageDeadLettered',
      'notifications.mcpAuthRequired',
      'notifications.oauthReauthRequired',
      'settings.securityPolicy.riskRules.blockedTitle',
      'settings.securityPolicy.riskRules.blockedDescription',
      'settings.securityPolicy.riskRules.rules.email_address.name',
    ]) {
      expect(shellLeaves.has(key), key).toBe(true);
      expect(deferredLeaves.has(key), key).toBe(false);
    }
    for (const key of ['growthDashboard.subtitle', 'kanban.sectionTitle', 'evalLab.golden5Pack.loadButton', 'memory.migrationWizard.cloudUploadHint', 'settings.lockedUse.title']) {
      expect(deferredLeaves.has(key), key).toBe(true);
      expect(shellLeaves.has(key), key).toBe(false);
    }
    // The shell is a key-level subset, not a second full copy of the locale.
    expect(shellLeaves.size).toBeLessThan(deferredLeaves.size + shellLeaves.size);
    expect(SSR_SHELL_NAMESPACES).toContain('memory');
  });

  it('deep-merges nested partial namespaces and settings from deferred', () => {
    const shell = {
      chat: { title: 'Chat' },
      settings: {
        menu: { defaultModel: 'Default Model' },
        defaultModel: { searchModels: 'Search models...' },
      },
    } as unknown as Messages;

    const deferred = {
      chat: { title: 'Should not overwrite', subtitle: 'Deferred subtitle' },
      settings: {
        account: { title: 'Account' },
        menu: { other: 'Other menu' },
      },
    } as unknown as Partial<Messages>;

    const merged = mergeMessages(shell, deferred);
    expect((merged.chat as unknown as Record<string, unknown>).title).toBe('Should not overwrite');
    expect((merged.chat as unknown as Record<string, unknown>).subtitle).toBe('Deferred subtitle');
    expect(merged.settings.defaultModel?.searchModels).toBe('Search models...');
    expect(merged.settings.account?.title).toBe('Account');
    expect((merged.settings.menu as Record<string, unknown>).other).toBe('Other menu');
  });
});
