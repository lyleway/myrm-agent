/** @vitest-environment jsdom */
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { SearchDialog } from '../search-dialog';
import { HISTORY_SEARCH_MAX_LENGTH } from '@/lib/constants/chat-history-search';
import type { SearchResult } from '@/services/chatHistorySearch';

const mockPush = vi.hoisted(() => vi.fn());
const mockSearchChatHistory = vi.hoisted(() => vi.fn());
const mockAddMentionReference = vi.hoisted(() => vi.fn());
const mockToastInfo = vi.hoisted(() => vi.fn());
const mockOnOpenChange = vi.hoisted(() => vi.fn());
const mockOnPick = vi.hoisted(() => vi.fn());

const mockChatState = vi.hoisted(() => ({
  chatId: 'current-chat-id',
  addMentionReference: mockAddMentionReference,
}));

const mockSonnerToast = vi.hoisted(() => {
  const fn = vi.fn();
  return Object.assign(fn, {
    success: vi.fn(),
    error: vi.fn(),
    warning: vi.fn(),
    info: (...args: unknown[]) => mockToastInfo(...args),
    promise: vi.fn(),
    loading: vi.fn(),
    dismiss: vi.fn(),
    message: vi.fn(),
  });
});

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: mockPush }),
}));

const stableT = (key: string) => key;

vi.mock('use-intl', () => ({
  useTranslations: () => stableT,
}));

vi.mock('sonner', () => ({
  toast: mockSonnerToast,
}));

vi.mock('@/services/chatHistorySearch', () => ({
  searchChatHistory: (...args: unknown[]) => mockSearchChatHistory(...args),
}));

vi.mock('@/store/useChatStore', () => ({
  default: Object.assign((selector: (state: typeof mockChatState) => unknown) => selector(mockChatState), {
    getState: () => mockChatState,
  }),
}));

const searchItem: SearchResult = {
  id: '42',
  chat_id: 'current-chat-id',
  chat_title: 'Current chat',
  role: 'assistant',
  content: 'matched content',
  snippet: 'matched snippet',
  sent_at: '2026-08-04T10:00:00.000Z',
};

const otherChatItem: SearchResult = {
  ...searchItem,
  id: '43',
  chat_id: 'other-chat-id',
  chat_title: 'Other chat',
};

describe('SearchDialog cite to composer', () => {
  beforeEach(() => {
    mockPush.mockReset();
    mockSearchChatHistory.mockReset();
    mockAddMentionReference.mockReset();
    mockToastInfo.mockReset();
    mockOnOpenChange.mockReset();
    mockChatState.chatId = 'current-chat-id';
    mockSearchChatHistory.mockResolvedValue({ items: [searchItem], total: 1 });
  });

  it('shows info toast when citing a result from the current chat', async () => {
    render(
      <SearchDialog open onOpenChange={mockOnOpenChange}>
        <div />
      </SearchDialog>,
    );

    const input = await screen.findByPlaceholderText('search.placeholder');
    fireEvent.change(input, { target: { value: 'hello' } });

    await waitFor(() => {
      expect(mockSearchChatHistory).toHaveBeenCalledWith('hello', 20, 0, undefined, undefined);
    });

    const citeButtons = screen.getAllByRole('button', { name: 'search.citeToComposer' });
    fireEvent.click(citeButtons[0]);

    expect(mockToastInfo).toHaveBeenCalledWith('search.citeSameChat');
    expect(mockAddMentionReference).not.toHaveBeenCalled();
    expect(mockOnOpenChange).toHaveBeenCalledWith(false);
  });

  it('adds prior_chat mention when citing a result from another chat', async () => {
    mockSearchChatHistory.mockResolvedValue({ items: [otherChatItem], total: 1 });

    render(
      <SearchDialog open onOpenChange={mockOnOpenChange}>
        <div />
      </SearchDialog>,
    );

    const input = await screen.findByPlaceholderText('search.placeholder');
    fireEvent.change(input, { target: { value: 'hello' } });

    await waitFor(() => {
      expect(mockSearchChatHistory).toHaveBeenCalled();
    });

    const citeButtons = screen.getAllByRole('button', { name: 'search.citeToComposer' });
    fireEvent.click(citeButtons[0]);

    expect(mockToastInfo).not.toHaveBeenCalled();
    expect(mockAddMentionReference).toHaveBeenCalledWith({
      type: 'prior_chat',
      label: '@chat:Other chat',
      path: 'other-chat-id',
      fileId: 'other-chat-id',
      source: 'special',
      size: null,
    });
    expect(mockOnOpenChange).toHaveBeenCalledWith(false);
  });
});

describe('SearchDialog query box', () => {
  it('stops typing and pasting at the characters the server accepts', async () => {
    render(
      <SearchDialog open onOpenChange={mockOnOpenChange}>
        <div />
      </SearchDialog>,
    );

    expect(await screen.findByPlaceholderText('search.placeholder')).toHaveAttribute(
      'maxlength',
      String(HISTORY_SEARCH_MAX_LENGTH),
    );
  });
});

describe('SearchDialog telling its host that a result was taken', () => {
  beforeEach(() => {
    mockPush.mockReset();
    mockSearchChatHistory.mockReset();
    mockAddMentionReference.mockReset();
    mockToastInfo.mockReset();
    mockOnOpenChange.mockReset();
    mockOnPick.mockReset();
    mockChatState.chatId = 'current-chat-id';
  });

  async function searchFor(item: SearchResult) {
    mockSearchChatHistory.mockResolvedValue({ items: [item], total: 1 });
    render(
      <SearchDialog open onOpenChange={mockOnOpenChange} onPick={mockOnPick}>
        <div />
      </SearchDialog>,
    );
    const input = await screen.findByPlaceholderText('search.placeholder');
    fireEvent.change(input, { target: { value: 'hello' } });
    await screen.findByRole('button', { name: new RegExp(item.chat_title ?? '') });
    return input;
  }

  it('opens the chat at the matched message and then tells the host', async () => {
    await searchFor(otherChatItem);

    fireEvent.click(screen.getByRole('button', { name: /Other chat/ }));

    expect(mockPush).toHaveBeenCalledExactlyOnceWith('/other-chat-id?highlight=43');
    expect(mockOnOpenChange).toHaveBeenCalledExactlyOnceWith(false);
    expect(mockOnPick).toHaveBeenCalledTimes(1);
  });

  it('does the same when the result is opened from the keyboard', async () => {
    const user = userEvent.setup();
    await searchFor(otherChatItem);

    screen.getByRole('button', { name: /Other chat/ }).focus();
    await user.keyboard('{Enter}');

    expect(mockPush).toHaveBeenCalledExactlyOnceWith('/other-chat-id?highlight=43');
    expect(mockOnPick).toHaveBeenCalledTimes(1);
  });

  it.each([
    { name: 'Enter', key: '{Enter}' },
    { name: 'Space', key: ' ' },
  ])('cites the result when $name is pressed on its cite button, without opening the chat', async ({ key }) => {
    const user = userEvent.setup();
    await searchFor(otherChatItem);

    screen.getAllByRole('button', { name: 'search.citeToComposer' })[0].focus();
    await user.keyboard(key);

    expect(mockAddMentionReference).toHaveBeenCalledTimes(1);
    expect(mockPush).not.toHaveBeenCalled();
    expect(mockOnPick).toHaveBeenCalledTimes(1);
  });

  it('keeps the cite buttons outside the button that opens the chat, so neither is a control inside a control', async () => {
    await searchFor(otherChatItem);

    const opener = screen.getByRole('button', { name: /Other chat/ });
    for (const cite of screen.getAllByRole('button', { name: 'search.citeToComposer' })) {
      expect(opener).not.toContainElement(cite);
    }
    expect(document.querySelector('[role="button"]')).toBeNull();
  });

  it('describes each opener by its snippet, so two hits in one chat are not announced alike', async () => {
    mockSearchChatHistory.mockResolvedValue({
      items: [
        { ...otherChatItem, id: '43', snippet: 'the first match' },
        { ...otherChatItem, id: '44', snippet: 'the second match' },
      ],
      total: 2,
    });
    render(
      <SearchDialog open onOpenChange={mockOnOpenChange}>
        <div />
      </SearchDialog>,
    );
    fireEvent.change(await screen.findByPlaceholderText('search.placeholder'), { target: { value: 'hello' } });

    const openers = await screen.findAllByRole('button', { name: /Other chat/ });

    expect(openers).toHaveLength(2);
    expect(openers[0]).toHaveAccessibleDescription(/the first match/);
    expect(openers[1]).toHaveAccessibleDescription(/the second match/);
  });

  it('tells the host after a result of another chat is cited into the composer', async () => {
    await searchFor(otherChatItem);

    fireEvent.click(screen.getAllByRole('button', { name: 'search.citeToComposer' })[0]);

    expect(mockAddMentionReference).toHaveBeenCalledTimes(1);
    expect(mockOnPick).toHaveBeenCalledTimes(1);
    expect(mockPush).not.toHaveBeenCalled();
  });

  it('tells the host even when the cited result belongs to the chat that is already open', async () => {
    await searchFor(searchItem);

    fireEvent.click(screen.getAllByRole('button', { name: 'search.citeToComposer' })[0]);

    expect(mockToastInfo).toHaveBeenCalledWith('search.citeSameChat');
    expect(mockOnPick).toHaveBeenCalledTimes(1);
  });

  it('does not tell the host when the dialog is only dismissed', async () => {
    const input = await searchFor(otherChatItem);

    fireEvent.keyDown(input, { key: 'Escape' });
    fireEvent.click(screen.getByRole('presentation'));

    expect(mockOnOpenChange).toHaveBeenCalledTimes(2);
    expect(mockOnOpenChange).toHaveBeenCalledWith(false);
    expect(mockOnPick).not.toHaveBeenCalled();
  });
});
