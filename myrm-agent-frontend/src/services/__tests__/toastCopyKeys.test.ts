import { describe, expect, it, vi } from 'vitest';

import en from '../../../locales/en.json';
import zh from '../../../locales/zh.json';

// The global test setup replaces next-intl, so the real formatter is loaded explicitly.
const { createTranslator } = await vi.importActual<typeof import('next-intl')>('next-intl');

const locales = { en, zh } as const;

type Values = Record<string, string | number>;

/**
 * Toast copy resolved outside React components (stores, libs) or with values. The values mirror the real call
 * sites: a renamed placeholder would render the raw `{name}` for users, and no other check sees that.
 */
const WITH_VALUES: ReadonlyArray<readonly [string, Values]> = [
  ['chat.cacheResetNotice', { reason: 'reason-x', tokens: 7 }],
  ['chat.pdfParsedPages', { fileName: 'report.pdf', parsed: 3, total: 9 }],
  ['chat.pdfScannedPages', { fileName: 'report.pdf', pages: '4-6' }],
  ['chat.pdfScannedPagesWithheld', { fileName: 'report.pdf', pages: '7-9' }],
  ['chat.pdfImageOptimized', { kept: 3, dropped: 8 }],
  ['chat.pdfFiguresTruncated', { kept: 3 }],
  ['chat.folderDrop.grantFailed', { path: '/data/projects' }],
  ['settings.sshVault.probeFailed', { host: 'host-x', message: 'message-x' }],
  ['settings.securityPolicy.profile.activated', { name: 'profile-x' }],
  ['settings.securityPolicy.privacy.routing.testSuccessLatency', { latency: 42 }],
  ['settings.skills.detail.securityReviewNote', { recommendation: 'recommendation-x' }],
  ['settings.skills.growth.approveFailedStaleBase', { name: 'skill-x' }],
  ['settings.skills.growth.approveFailedUnloadable', { name: 'skill-x' }],
  ['agent.openapi.presetAdded', { name: 'preset-x' }],
  ['channels.dataPlane.deletedCount', { count: 1 }],
  ['channels.dataPlane.deletedCount', { count: 5 }],
  ['memory.shareRules.exported', { count: 1 }],
  ['memory.shareRules.exported', { count: 5 }],
  ['memory.shareRules.copied', { count: 1 }],
  ['memory.shareRules.copied', { count: 5 }],
  ['notifications.healthAlertTip', { tip: 'tip-x' }],
  ['notifications.budgetRemaining', { dimension: 'dimension-x', remaining: '0.1234' }],
  ['notifications.subagentStaleDescription', { minutes: 3, tokens: 25 }],
  ['notifications.subagentStaleStats', { minutes: 3, tokens: 25 }],
  ['settings.wiki.errors.repairTypesPartial', { repaired: 4, scanned: 9 }],
  ['settings.wiki.errors.repairPublicationPartial', { repaired: 4, scanned: 9, reindexed: 7 }],
  ['settings.wiki.errors.reindexVectorsPartial', { concepts: 22, sidecars: 33, assets: 44, failed: 1 }],
  ['settings.wiki.errors.reindexVectorsPartial', { concepts: 22, sidecars: 33, assets: 44, failed: 5 }],
  ['settings.wiki.import.folderResult', { imported: 1 }],
  ['settings.wiki.import.folderResult', { imported: 5 }],
  ['settings.wiki.import.folderResultWithSkips', { imported: 1, skipped: 2 }],
  ['settings.wiki.import.folderResultWithSkips', { imported: 5, skipped: 2 }],
];

const WITHOUT_VALUES = [
  'agent.configEditor.goToSettings',
  'common.apiErrorDetails',
  'common.apiErrorTraceId',
  'common.errorTitle',
  'common.retry',
  'common.unknownError',
  'common.clipboard.copied',
  'common.clipboard.copyFailed',
  'common.clipboard.readBlocked',
  'common.clipboard.readRefused',
  'common.clipboard.readFailed',
  'notifications.agentProfileRollbackSuccess',
  'Goal.subgoalAddFailed',
  'Goal.subgoalRemoveFailed',
  'Goal.budgetUpdateFailed',
  'Goal.goalActionStale',
  'Goal.goalActionUnconfirmed',
  'commands.builtin.goalActionStale',
  'commands.builtin.goalActionUnconfirmed',
  'settings.skills.permissions.approveFailed',
  'settings.skills.detail.forceEnableFailed',
  'settings.wiki.import.noFilesFound',
] as const;

describe.each(Object.entries(locales))('toast copy keys in %s', (locale, messages) => {
  const translator = createTranslator({ locale, messages });

  it.each(WITH_VALUES)('formats %s with the values the call site passes', (key, values) => {
    const text = translator(key as never, values as never);

    expect(text, `${key} should resolve`).not.toBe(key);
    expect(text).not.toMatch(/[{}]/);
    for (const value of Object.values(values)) {
      expect(text, `${key} should render ${String(value)}`).toContain(String(value));
    }
  });

  it.each(WITHOUT_VALUES)('resolves %s', (key) => {
    const text = translator(key as never);

    expect(text.trim().length).toBeGreaterThan(0);
    expect(text).not.toBe(key);
  });

  it('drops the uncached-token clause from the cache reset notice when nothing was uncached', () => {
    const withTokens = translator('chat.cacheResetNotice' as never, { reason: 'reason-x', tokens: 7 } as never);
    const withoutTokens = translator('chat.cacheResetNotice' as never, { reason: 'reason-x', tokens: 0 } as never);

    expect(withoutTokens).toContain('reason-x');
    expect(withoutTokens).not.toMatch(/[{}]/);
    expect(withoutTokens.length).toBeLessThan(withTokens.length);
  });
});
