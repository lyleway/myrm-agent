/** @vitest-environment jsdom */
import { render, screen, waitFor } from '@testing-library/react';
import { NextIntlClientProvider } from 'next-intl';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import useChatStore from '@/store/useChatStore';
import useConfigStore from '@/store/useConfigStore';
import en from '../../../../../locales/en.json';
import WorkingStateBadge from '../WorkingStateBadge';

const getWorkingState = vi.hoisted(() => vi.fn());

vi.mock('@/services/memory', () => ({ getWorkingState }));
vi.mock('next-intl', async (importOriginal) => importOriginal<typeof import('next-intl')>());

function renderBadge(chatId?: string) {
  return render(
    <NextIntlClientProvider locale="en" messages={en}>
      <WorkingStateBadge chatId={chatId} />
    </NextIntlClientProvider>,
  );
}

describe('WorkingStateBadge', () => {
  beforeEach(() => {
    getWorkingState.mockReset();
    useChatStore.setState({ incognitoMode: false, isMessagesLoaded: true });
    useConfigStore.setState({ enableMemory: true });
  });

  it('renders the persisted working state in an inline popover chip', async () => {
    getWorkingState.mockResolvedValue({
      content: 'Finish the release checklist',
      updated_at: null,
      ttl_days: 7,
      expired: false,
    });

    renderBadge();

    const trigger = await screen.findByTestId('working-state-badge');
    expect(trigger).toHaveTextContent('Working State');
    expect(trigger).toHaveAttribute('title', 'Finish the release checklist');
  });

  it('wraps long unbroken content in the opened popover body', async () => {
    const longUrl = `https://example.com/${'a'.repeat(180)}`;
    getWorkingState.mockResolvedValue({
      content: longUrl,
      updated_at: null,
      ttl_days: 7,
      expired: false,
    });

    renderBadge();

    const trigger = await screen.findByTestId('working-state-badge');
    const { fireEvent } = await import('@testing-library/react');
    fireEvent.click(trigger);
    const body = await screen.findByText(longUrl);
    expect(body).toHaveClass('break-words');
  });

  it('does not render expired or empty state', async () => {
    getWorkingState.mockResolvedValue({
      content: 'Old task',
      updated_at: null,
      ttl_days: 7,
      expired: true,
    });

    const { container } = renderBadge();

    await waitFor(() => expect(getWorkingState).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });

  it('reads quietly: a failed read renders nothing and never raises the global error toast', async () => {
    getWorkingState.mockRejectedValue(new Error('Memory system unavailable'));

    const { container } = renderBadge();

    await waitFor(() => expect(getWorkingState).toHaveBeenCalledWith({ silent: true }));
    expect(container).toBeEmptyDOMElement();
  });

  it('does not read working state in incognito mode', () => {
    useChatStore.setState({ incognitoMode: true });

    const { container } = renderBadge();

    expect(container).toBeEmptyDOMElement();
    expect(getWorkingState).not.toHaveBeenCalled();
  });

  it('waits for chat hydration before reading a chat-scoped state', async () => {
    useChatStore.setState({ isMessagesLoaded: false });

    const { container } = renderBadge('chat-1');

    expect(container).toBeEmptyDOMElement();
    expect(getWorkingState).not.toHaveBeenCalled();

    useChatStore.setState({ isMessagesLoaded: true });
    await waitFor(() => expect(getWorkingState).toHaveBeenCalled());
  });

  it('does not read working state when memory is disabled', () => {
    useConfigStore.setState({ enableMemory: false });

    const { container } = renderBadge();

    expect(container).toBeEmptyDOMElement();
    expect(getWorkingState).not.toHaveBeenCalled();
  });
});
