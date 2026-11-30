/** @vitest-environment jsdom */

import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { ImportReport } from '@/services/instanceArchive';
import { ImportReportView } from '../ImportReportView';

const intl = vi.hoisted(() => ({ locale: 'en' as 'en' | 'zh' }));
vi.mock('next-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => intl.locale));

const report = (autonomousTasksReset: number): ImportReport => ({
  session_id: 's1',
  created_at: '2026-09-13T12:00:00Z',
  counts: { chats: 12 },
  current_counts: {},
  executable: {},
  reentry: [],
  paused_jobs: 0,
  autonomous_tasks_reset: autonomousTasksReset,
  missing_paths: 0,
  unreadable_count: 0,
  identity_dropped: false,
  config_key_carried: false,
});

/** What a person reads in each interface language when a restore takes Full Autonomy off board tasks. */
const NOTE = {
  en: {
    one: '1 board task goes back to Ask first, because Full Autonomy is never kept in a backup. Choose it again when you create a task.',
    many: '3 board tasks go back to Ask first, because Full Autonomy is never kept in a backup. Choose it again when you create a task.',
  },
  zh: {
    one: '1 个看板任务的完全自主不会随备份保留，已改回先询问；需要时请在新建任务时重新选择。',
    many: '3 个看板任务的完全自主不会随备份保留，已改回先询问；需要时请在新建任务时重新选择。',
  },
} as const;

describe.each(['en', 'zh'] as const)('import review note about board tasks in %s', (locale) => {
  it.each([
    [1, 'one'],
    [3, 'many'],
  ] as const)('words the note for %i task(s)', (count, form) => {
    intl.locale = locale;

    render(<ImportReportView report={report(count)} acknowledged={false} onAcknowledgedChange={vi.fn()} />);

    expect(screen.getByText(NOTE[locale][form])).toBeInTheDocument();
  });
});
