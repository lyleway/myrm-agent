import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { Message } from '@/store/chat/types';
import useChatStore from '@/store/useChatStore';

import { useMobileSheetEntries } from '../useMobileSheetEntries';

const hoisted = vi.hoisted(() => ({ fork: vi.fn(), toast: vi.fn(), addPane: vi.fn() }));

vi.mock('next-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => 'en'));
vi.mock('@/services/fork-api', () => ({ forkConversation: (...args: unknown[]) => hoisted.fork(...args) }));
vi.mock('@/services/i18nToastService', () => ({ showI18nToast: (...args: unknown[]) => hoisted.toast(...args) }));
vi.mock('@/store/useWorkspaceStore', () => ({
  default: { getState: () => ({ addPane: hoisted.addPane }) },
}));

const message = (messageId: string, role: Message['role']): Message => ({
  messageId,
  chatId: 'chat-1',
  role,
  content: 'text',
  createdAt: new Date(),
});

const setChat = (overrides: { chatId?: string; messages?: Message[]; loading?: boolean } = {}) =>
  useChatStore.setState({
    chatId: 'chat-1',
    messages: [message('m1', 'user'), message('m2', 'assistant')],
    loading: false,
    ...overrides,
  });

function renderEntries() {
  const onClose = vi.fn();
  const view = renderHook(() => useMobileSheetEntries({ onClose }));
  const fork = () => view.result.current.find((entry) => entry.key === 'fork');
  return { onClose, fork };
}

beforeEach(() => {
  vi.resetAllMocks();
  setChat();
});

describe('useMobileSheetEntries fork entry', () => {
  it('is offered for a chat with messages that is not busy', () => {
    expect(renderEntries().fork()).toBeDefined();
  });

  it.each([
    { name: 'there is no chat', overrides: { chatId: undefined } },
    { name: 'the chat has no messages', overrides: { messages: [] } },
    { name: 'a reply is running', overrides: { loading: true } },
  ])('is left out when $name', ({ overrides }) => {
    setChat(overrides);

    expect(renderEntries().fork()).toBeUndefined();
  });

  it('forks from the last message, says so, opens the branch, and closes the sheet', async () => {
    hoisted.fork.mockResolvedValue({ success: true, data: { new_chat_id: 'chat-2' } });
    const { fork, onClose } = renderEntries();

    await act(async () => fork()?.onClick?.());

    expect(hoisted.fork).toHaveBeenCalledExactlyOnceWith('chat-1', 1);
    expect(hoisted.toast).toHaveBeenCalledExactlyOnceWith('commands.builtin.forkSuccess', undefined, {
      type: 'success',
    });
    expect(hoisted.addPane).toHaveBeenCalledExactlyOnceWith('chat-2');
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('says in the interface language that forking failed when the request fails, since the request itself stays silent', async () => {
    hoisted.fork.mockRejectedValue(new Error('offline'));
    const errors = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    const { fork, onClose } = renderEntries();

    await act(async () => fork()?.onClick?.());

    expect(hoisted.toast).toHaveBeenCalledExactlyOnceWith('commands.builtin.forkFailed', undefined, {
      type: 'error',
    });
    expect(hoisted.addPane).not.toHaveBeenCalled();
    expect(onClose).toHaveBeenCalledTimes(1);
    errors.mockRestore();
  });

  it('says it failed when the answer holds no new chat', async () => {
    hoisted.fork.mockResolvedValue({ success: true, data: { new_chat_id: null } });
    const { fork } = renderEntries();

    await act(async () => fork()?.onClick?.());

    expect(hoisted.toast).toHaveBeenCalledExactlyOnceWith('commands.builtin.forkFailed', undefined, {
      type: 'error',
    });
    expect(hoisted.addPane).not.toHaveBeenCalled();
  });
});
