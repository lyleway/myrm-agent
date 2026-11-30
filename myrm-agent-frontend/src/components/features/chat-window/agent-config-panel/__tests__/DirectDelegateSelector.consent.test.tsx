/**
 * Choosing an external agent in a chat that already has messages asks whether to hand it those messages first.
 *
 * Real scenario: Claude ran out of its quota in the middle of a task; the user picks Codex to carry on. The answer is
 * remembered for this chat and this agent only, and nothing changes until the user has answered.
 */
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { Message } from '@/store/chat/types';
import useChatStore from '@/store/useChatStore';
import { expectNonNull } from '@/test-utils/expectDefined';

const mocks = vi.hoisted(() => ({
  locale: 'en' as 'en' | 'zh',
  agents: [
    { name: 'claude', enabled: true },
    { name: 'codex', enabled: true },
  ],
}));

vi.mock('next-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => mocks.locale));
vi.mock('@/hooks/settings/useStoredConfig', () => ({ useStoredConfig: () => ({ agents: mocks.agents }) }));

import DirectDelegateSelector from '../DirectDelegateSelector';

type User = ReturnType<typeof userEvent.setup>;

const baseConfig = { selectedSkillIds: [], selectedMcpNames: [], systemPrompt: '', useGlobalInstruction: true };
const session = () => useChatStore.getState().agentConfig;

function openChat(chatId: string | undefined, messageCount: number) {
  useChatStore.setState({
    chatId,
    messages: Array.from({ length: messageCount }, (_, index) => ({
      messageId: `m-${index}`,
      role: index % 2 === 0 ? 'user' : 'assistant',
      content: `message ${index}`,
    })) as Message[],
  });
}

async function pick(user: User, shown: string | RegExp, option: string) {
  const trigger = screen.getByText(shown).closest('button');
  expectNonNull(trigger, `the select showing "${shown}"`);
  await user.click(trigger);
  await user.click(await screen.findByRole('option', { name: option }));
}

const noDialog = () => expect(screen.queryByRole('alertdialog')).toBeNull();

beforeEach(() => {
  mocks.locale = 'en';
  useChatStore.setState({ agentConfig: null });
  openChat('chat-1', 2);
});

describe('choosing an external agent in a chat that already has messages', () => {
  it('asks before anything changes, naming the agent', async () => {
    const user = userEvent.setup();
    render(<DirectDelegateSelector />);

    await pick(user, 'Off (via main model)', 'codex');

    expect(await screen.findByRole('alertdialog')).toHaveTextContent('Share this conversation with codex?');
    expect(screen.getByRole('alertdialog')).toHaveTextContent('If you share, codex receives the messages so far');
    expect(session()?.forceExternalAgent).toBeUndefined();
  });

  it('hands the agent the conversation, for this chat and this agent only, when the user shares it', async () => {
    const user = userEvent.setup();
    render(<DirectDelegateSelector />);
    await pick(user, 'Off (via main model)', 'codex');

    await user.click(await screen.findByRole('button', { name: 'Share conversation' }));

    expect(session()).toMatchObject({
      forceExternalAgent: 'codex',
      externalHistoryConsent: { chatId: 'chat-1', agent: 'codex' },
    });
    noDialog();
  });

  it('routes the chat to the agent without handing it the conversation when the user does not share', async () => {
    useChatStore.setState({
      agentConfig: { ...baseConfig, externalHistoryConsent: { chatId: 'chat-1', agent: 'claude' } },
    });
    const user = userEvent.setup();
    render(<DirectDelegateSelector />);
    await pick(user, 'Off (via main model)', 'codex');

    await user.click(await screen.findByRole('button', { name: "Don't share" }));

    expect(session()?.forceExternalAgent).toBe('codex');
    expect(session()?.externalHistoryConsent).toBeUndefined();
    noDialog();
  });

  it.each([
    ['Cancel', async (user: User) => user.click(await screen.findByRole('button', { name: 'Cancel' }))],
    ['Escape', async (user: User) => user.keyboard('{Escape}')],
  ])('changes nothing when the user answers with %s', async (_how, dismiss) => {
    useChatStore.setState({ agentConfig: { ...baseConfig, forceExternalAgent: 'claude' } });
    const user = userEvent.setup();
    render(<DirectDelegateSelector />);
    await pick(user, 'claude', 'codex');
    await screen.findByRole('alertdialog');

    await dismiss(user);

    await waitFor(noDialog);
    expect(session()?.forceExternalAgent).toBe('claude');
    expect(session()?.externalHistoryConsent).toBeUndefined();
    expect(screen.getByText('claude')).toBeInTheDocument();
  });

  it('records no agreement when the chat is gone by the time the user answers', async () => {
    const user = userEvent.setup();
    render(<DirectDelegateSelector />);
    await pick(user, 'Off (via main model)', 'codex');
    act(() => useChatStore.setState({ chatId: undefined }));

    await user.click(await screen.findByRole('button', { name: 'Share conversation' }));

    expect(session()?.forceExternalAgent).toBe('codex');
    expect(session()?.externalHistoryConsent).toBeUndefined();
  });

  it('takes the agreement back when the external agent is turned off', async () => {
    useChatStore.setState({
      agentConfig: {
        ...baseConfig,
        forceExternalAgent: 'codex',
        externalHistoryConsent: { chatId: 'chat-1', agent: 'codex' },
      },
    });
    const user = userEvent.setup();
    render(<DirectDelegateSelector />);

    await pick(user, 'codex', 'Off (via main model)');

    expect(session()?.forceExternalAgent).toBeUndefined();
    expect(session()?.externalHistoryConsent).toBeUndefined();
    noDialog();
  });

  it('words the question in the language of the interface', async () => {
    mocks.locale = 'zh';
    const user = userEvent.setup();
    render(<DirectDelegateSelector />);

    await pick(user, '关闭（经由主模型）', 'codex');

    expect(await screen.findByRole('alertdialog')).toHaveTextContent('把这个对话交给 codex？');
    expect(screen.getByRole('button', { name: '共享对话' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '不共享' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '取消' })).toBeInTheDocument();
  });
});

describe('choosing an external agent where there is nothing to hand over', () => {
  it.each([
    ['a chat without messages', 'chat-1', 0],
    ['a chat that does not exist yet', undefined, 3],
  ])('routes straight to the agent in %s', async (_case, chatId, messageCount) => {
    openChat(chatId, messageCount);
    const user = userEvent.setup();
    render(<DirectDelegateSelector />);

    await pick(user, 'Off (via main model)', 'codex');
    await act(async () => undefined);

    expect(session()?.forceExternalAgent).toBe('codex');
    expect(session()?.externalHistoryConsent).toBeUndefined();
    noDialog();
  });
});
