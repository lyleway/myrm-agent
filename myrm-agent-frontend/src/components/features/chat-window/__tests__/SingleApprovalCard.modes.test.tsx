'use client';

/**
 * The answers of the card that are not an edit: allow the domain of the call, back out of a rejection, finish or give
 * up a handover.
 */
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import SingleApprovalCard from '@/components/features/chat-window/SingleApprovalCard';
import type { ToolApprovalRequest } from '@/store/chat/types';

import { approvalRequest } from './approvalKit';

const stableT = (key: string) => key;

vi.mock('next-intl', () => ({
  useLocale: () => 'en',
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

function renderCard(request: ToolApprovalRequest) {
  const onResolve = vi.fn(async () => {});
  render(<SingleApprovalCard request={request} onResolve={onResolve} isLoading={false} />);
  return onResolve;
}

describe('SingleApprovalCard answers', () => {
  it('allows the domain of the call, and nothing else with it', () => {
    const onResolve = renderCard(
      approvalRequest({
        toolName: 'web_fetch_tool',
        toolInput: { url: 'https://example.com/a' },
        domainApproval: true,
        domains: ['example.com'],
      }),
    );

    fireEvent.click(screen.getByRole('button', { name: 'domain.allowDomain' }));

    expect(onResolve).toHaveBeenCalledExactlyOnceWith('req-1', 'approve', { allow_domain: true });
  });

  it('goes back to the call when the rejection is cancelled', () => {
    const onResolve = renderCard(approvalRequest());
    fireEvent.click(screen.getByRole('button', { name: 'reject' }));
    expect(screen.getByText('rejectTitle')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'cancel' }));

    expect(screen.queryByText('rejectTitle')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'approve' })).toBeInTheDocument();
    expect(onResolve).not.toHaveBeenCalled();
  });

  describe('of a handover', () => {
    const handover = approvalRequest({ displayMode: 'handover', toolInput: { value: 'Sign in, then press done' } });

    it('shows what the person is asked to do, and approves when they say it is done', () => {
      const onResolve = renderCard(handover);
      expect(screen.getByText('Sign in, then press done')).toBeInTheDocument();

      fireEvent.click(screen.getByRole('button', { name: 'handoverDone' }));

      expect(onResolve).toHaveBeenCalledExactlyOnceWith('req-1', 'approve', {});
    });

    it('rejects, saying the person cancelled, when they give up', () => {
      const onResolve = renderCard(handover);

      fireEvent.click(screen.getByRole('button', { name: 'cancel' }));

      expect(onResolve).toHaveBeenCalledExactlyOnceWith('req-1', 'reject', { feedback: 'User cancelled handover.' });
    });
  });
});
