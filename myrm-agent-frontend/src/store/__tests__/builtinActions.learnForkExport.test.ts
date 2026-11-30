/**
 * The /learn, /fork and /export commands: what each does when the chat cannot take it, and what the person is told.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { expectDefined } from '@/test-utils/expectDefined';

const mocks = vi.hoisted(() => ({
  chat: { chatId: 'chat-1' as string | null, loading: false, messages: [{ id: 'm1' }] as Array<{ id: string }> },
  showI18nToast: vi.fn(),
  submitLearnMessage: vi.fn(),
  forkConversation: vi.fn(),
  addPane: vi.fn(),
  exportChat: vi.fn(),
  copyAsMarkdown: vi.fn(),
  toastLoading: vi.fn(),
  toastDismiss: vi.fn(),
}));

vi.mock('@/services/i18nToastService', () => ({ showI18nToast: mocks.showI18nToast }));
vi.mock('sonner', () => ({ toast: { loading: mocks.toastLoading, dismiss: mocks.toastDismiss } }));
vi.mock('@/store/useChatStore', () => ({ default: { getState: () => mocks.chat } }));
vi.mock('@/store/useWorkspaceStore', () => ({ default: { getState: () => ({ addPane: mocks.addPane }) } }));
vi.mock('@/lib/skills/submitLearnMessage', () => ({ submitLearnMessage: mocks.submitLearnMessage }));
vi.mock('@/services/fork-api', () => ({ forkConversation: mocks.forkConversation }));
vi.mock('@/services/chat', () => ({ exportChat: mocks.exportChat }));
vi.mock('@/lib/utils/chat-export', () => ({ copyAsMarkdown: mocks.copyAsMarkdown }));

import { buildBuiltinActions } from '../builtinActions';

function run(name: string, input: string) {
  const action = buildBuiltinActions().find((candidate) => candidate.name === name);
  expectDefined(action, `Action ${name}`);
  return action.execute(input);
}

beforeEach(() => {
  vi.clearAllMocks();
  mocks.toastLoading.mockReturnValue('toast-id');
  mocks.chat.chatId = 'chat-1';
  mocks.chat.loading = false;
  mocks.chat.messages = [{ id: 'm1' }];
});

describe('/learn', () => {
  it('hands the typed command to the learn submission and clears the input once it started', async () => {
    mocks.submitLearnMessage.mockResolvedValue({ ok: true, message: 'learn', chatId: 'chat-1' });

    expect(await run('learn', '/learn https://example.dev')).toEqual({ success: true, newInputValue: '' });
    expect(mocks.submitLearnMessage).toHaveBeenCalledWith({ input: '/learn https://example.dev' });
    expect(mocks.showI18nToast).toHaveBeenCalledWith('chat.extractToSkill.started', undefined, { type: 'info' });
  });

  it('says there is no chat to learn from', async () => {
    mocks.submitLearnMessage.mockResolvedValue({ ok: false, reason: 'no_chat' });

    expect(await run('learn', '/learn x')).toEqual({ success: false, error: 'No active chat' });
    expect(mocks.showI18nToast).toHaveBeenCalledWith('chat.sendBlocked.title', undefined, {
      descriptionKey: 'chat.sendBlocked.noChatDescription',
      type: 'warning',
    });
  });

  it('says the chat is busy', async () => {
    mocks.submitLearnMessage.mockResolvedValue({ ok: false, reason: 'busy' });

    expect(await run('learn', '/learn x')).toEqual({ success: false, error: 'Chat is busy' });
    expect(mocks.showI18nToast).toHaveBeenCalledWith('chat.extractToSkill.busy', undefined, { type: 'warning' });
  });

  it('keeps the bare command in the input when nothing follows it', async () => {
    mocks.submitLearnMessage.mockResolvedValue({ ok: false, reason: 'empty' });

    expect(await run('learn', '/learn')).toEqual({ success: true, newInputValue: '/learn' });
    expect(mocks.showI18nToast).not.toHaveBeenCalled();
  });

  it('leaves the typed command alone when the send was refused, since the send already said why', async () => {
    mocks.submitLearnMessage.mockResolvedValue({ ok: false, reason: 'refused' });

    expect(await run('learn', '/learn x')).toEqual({ success: false, error: 'Learn refused' });
    expect(mocks.showI18nToast).not.toHaveBeenCalled();
  });

  it('reports any other failure', async () => {
    mocks.submitLearnMessage.mockResolvedValue({ ok: false, reason: 'error' });

    expect(await run('learn', '/learn x')).toEqual({ success: false, error: 'Learn failed' });
    expect(mocks.showI18nToast).toHaveBeenCalledWith('chat.extractToSkill.error', undefined, { type: 'error' });
  });
});

describe('/fork', () => {
  it('needs a chat', async () => {
    mocks.chat.chatId = null;

    expect(await run('fork', '/fork')).toEqual({ success: false, error: 'No active chat' });
    expect(mocks.forkConversation).not.toHaveBeenCalled();
  });

  it('refuses while a reply is streaming', async () => {
    mocks.chat.loading = true;

    expect(await run('fork', '/fork')).toEqual({ success: false, error: 'Cannot fork while streaming' });
    expect(mocks.showI18nToast).toHaveBeenCalledWith('commands.builtin.forkStreamingBlocked', undefined, {
      type: 'warning',
    });
    expect(mocks.forkConversation).not.toHaveBeenCalled();
  });

  it('refuses a chat with no messages to fork from', async () => {
    mocks.chat.messages = [];

    expect(await run('fork', '/fork')).toEqual({ success: false, error: 'No messages to fork from' });
    expect(mocks.showI18nToast).toHaveBeenCalledWith('commands.builtin.forkEmpty', undefined, { type: 'info' });
  });

  it('forks at the last message under the title that was typed and opens the branch in a pane', async () => {
    mocks.chat.messages = [{ id: 'm1' }, { id: 'm2' }, { id: 'm3' }];
    mocks.forkConversation.mockResolvedValue({ success: true, data: { new_chat_id: 'chat-2' } });

    expect(await run('fork', '/fork  Branch A ')).toEqual({ success: true, newInputValue: '' });
    expect(mocks.forkConversation).toHaveBeenCalledWith('chat-1', 2, 'Branch A');
    expect(mocks.toastDismiss).toHaveBeenCalledWith('toast-id');
    expect(mocks.showI18nToast).toHaveBeenCalledWith('commands.builtin.forkSuccess', undefined, { type: 'success' });
    expect(mocks.addPane).toHaveBeenCalledWith('chat-2');
  });

  it('forks without a title when none was typed', async () => {
    mocks.forkConversation.mockResolvedValue({ success: true, data: { new_chat_id: 'chat-2' } });

    await run('fork', '/fork');

    expect(mocks.forkConversation).toHaveBeenCalledWith('chat-1', 0, undefined);
  });

  it.each([
    [
      'a refused response',
      () => mocks.forkConversation.mockResolvedValue({ success: false, data: { new_chat_id: '' } }),
    ],
    ['a rejected request', () => mocks.forkConversation.mockRejectedValue(new Error('offline'))],
  ])('reports %s and opens no pane', async (_name, arrange) => {
    arrange();

    expect(await run('fork', '/fork')).toEqual({ success: false, error: 'Fork failed' });
    expect(mocks.toastDismiss).toHaveBeenCalledWith('toast-id');
    expect(mocks.showI18nToast).toHaveBeenCalledWith('commands.builtin.forkFailed', undefined, { type: 'error' });
    expect(mocks.addPane).not.toHaveBeenCalled();
  });
});

describe('/export', () => {
  it('needs a chat', async () => {
    mocks.chat.chatId = null;

    expect(await run('export', '/export')).toEqual({ success: false, error: 'No active chat' });
  });

  it('copies the chat as markdown with its secrets redacted', async () => {
    const data = { id: 'chat-1' };
    mocks.exportChat.mockResolvedValue(data);

    expect(await run('export', '/export copy')).toEqual({ success: true, newInputValue: '' });
    expect(mocks.exportChat).toHaveBeenCalledWith('chat-1', { redactSecrets: true });
    expect(mocks.copyAsMarkdown).toHaveBeenCalledWith(data);
    expect(mocks.showI18nToast).toHaveBeenCalledWith('chat.exportChat.copySuccessRedacted', undefined, {
      type: 'success',
    });
  });

  it('reports a copy that failed without claiming success', async () => {
    mocks.exportChat.mockRejectedValue(new Error('offline'));

    expect(await run('export', '/export copy')).toEqual({ success: false, error: 'Copy failed' });
    expect(mocks.copyAsMarkdown).not.toHaveBeenCalled();
    expect(mocks.showI18nToast).not.toHaveBeenCalled();
  });

  it('opens the export dialog with the format that was asked for, whichever alias asked', async () => {
    const heard: Array<{ chatId: string; format?: string }> = [];
    const listener = (event: Event) => heard.push((event as CustomEvent<{ chatId: string; format?: string }>).detail);
    window.addEventListener('myrm:open-session-export', listener);
    try {
      expect(await run('export', '/save HTML')).toEqual({ success: true, newInputValue: '' });
      await run('export', '/export');
    } finally {
      window.removeEventListener('myrm:open-session-export', listener);
    }

    expect(heard).toEqual([
      { chatId: 'chat-1', format: 'html' },
      { chatId: 'chat-1', format: undefined },
    ]);
  });
});
