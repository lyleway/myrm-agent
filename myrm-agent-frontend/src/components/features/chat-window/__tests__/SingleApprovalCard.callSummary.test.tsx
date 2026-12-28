'use client';

/**
 * The call summary on an approval card: one line in the viewer's language, and gone once the person edits the call,
 * since the line would then name a task the call no longer targets.
 */
import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import SingleApprovalCard from '@/components/features/chat-window/SingleApprovalCard';
import type { ToolApprovalRequest } from '@/store/chat/types';

import { approvalRequest } from './approvalKit';

const { locale } = vi.hoisted(() => ({ locale: { current: 'en' } }));
const stableT = (key: string) => key;

vi.mock('next-intl', () => ({
  useLocale: () => locale.current,
  useTranslations: () => stableT,
}));

vi.mock('sonner', async () => (await import('./approvalKit')).sonnerMock());

vi.mock('@/store/useDesktopInspectorStore', () => ({
  default: (selector: (state: { viewData: null }) => unknown) => selector({ viewData: null }),
  selectScopedDesktopViewData: () => null,
}));

vi.mock('@/store/useBrowserInspectorStore', () => ({
  default: (selector: (state: { viewData: null }) => unknown) => selector({ viewData: null }),
  selectScopedBrowserViewData: () => null,
}));

const SUMMARY = {
  en: 'Delete scheduled task "Daily report", with its run records and monitor baseline',
  zh: '删除定时任务「Daily report」，连带删除其运行记录与监视基线',
};

const removeTask = (overrides: Partial<ToolApprovalRequest> = {}) =>
  approvalRequest({
    toolName: 'cron_manage_tool',
    toolInput: { action: 'remove', job_id: 'job-1' },
    callSummary: SUMMARY,
    ...overrides,
  });

function renderCard(request: ToolApprovalRequest) {
  render(<SingleApprovalCard request={request} onResolve={vi.fn(async () => {})} isLoading={false} />);
}

/** The box the edit view gives a key: the one beside the label that names it. */
function boxOf(key: string): HTMLInputElement | HTMLTextAreaElement {
  const box = screen.getByText(key, { selector: 'label' }).parentElement?.querySelector('input, textarea');
  if (!box) {
    throw new Error(`The edit view has no box for ${key}`);
  }
  return box as HTMLInputElement | HTMLTextAreaElement;
}

const summaryLine = () => screen.queryByTestId('approval-call-summary');

describe('SingleApprovalCard call summary', () => {
  beforeEach(() => {
    locale.current = 'en';
  });

  it('shows the English line in the English interface', () => {
    renderCard(removeTask());

    expect(summaryLine()?.textContent).toBe(SUMMARY.en);
  });

  it('shows the Chinese line in the Chinese interface', () => {
    locale.current = 'zh-CN';
    renderCard(removeTask());

    expect(summaryLine()?.textContent).toBe(SUMMARY.zh);
  });

  it('shows no summary line when the harness sent none', () => {
    renderCard(removeTask({ callSummary: undefined }));

    expect(summaryLine()).toBeNull();
  });

  it('keeps the summary when the edit view is opened and closed without a change', () => {
    renderCard(removeTask());
    fireEvent.click(screen.getByRole('button', { name: 'edit' }));
    fireEvent.click(screen.getByRole('button', { name: 'cancel' }));

    expect(summaryLine()?.textContent).toBe(SUMMARY.en);
  });

  it('hides the summary once the person edits the call, since it would name a task the call no longer targets', () => {
    renderCard(removeTask());
    fireEvent.click(screen.getByRole('button', { name: 'edit' }));
    fireEvent.change(boxOf('job_id'), { target: { value: 'job-2' } });
    fireEvent.click(screen.getByRole('button', { name: 'cancel' }));

    expect(summaryLine()).toBeNull();
  });
});
