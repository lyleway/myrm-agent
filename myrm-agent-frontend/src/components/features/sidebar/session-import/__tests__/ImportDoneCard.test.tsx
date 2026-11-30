import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ImportDoneCard, type ImportDone } from '../ImportDoneCard';

const state = vi.hoisted(() => ({ locale: 'en' as 'en' | 'zh' }));

vi.mock('next-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => state.locale));

const saved = (overrides: Partial<Extract<ImportDone, { kind: 'saved' }>> = {}): ImportDone => ({
  kind: 'saved',
  title: 'Fix the build',
  chatId: 'chat-1',
  agent: 'claude',
  created: true,
  continues: true,
  ...overrides,
});

const transcript = (rounds: number): ImportDone => ({
  kind: 'transcript',
  title: 'Pasted talk',
  chatId: 'chat-2',
  rounds,
});

function setup(done: ImportDone) {
  const handlers = { onOpen: vi.fn(), onContinue: vi.fn(), onAnother: vi.fn() };
  render(<ImportDoneCard done={done} {...handlers} />);
  return { ...handlers, user: userEvent.setup() };
}

beforeEach(() => {
  state.locale = 'en';
});

describe('a conversation brought in from an agent that can carry on', () => {
  it('says what was done and that the agent can go on from there', () => {
    setup(saved());

    expect(screen.getByText('Conversation brought in')).toBeVisible();
    expect(screen.getByText('Fix the build')).toBeVisible();
    expect(screen.getByText('claude can carry on from where you left off.')).toBeVisible();
    expect(screen.getByText('Passwords and keys in it were removed.')).toBeVisible();
  });

  it('offers both ways on and picks neither: open the chat, or send what follows to the agent', async () => {
    const { onOpen, onContinue, user } = setup(saved());

    await user.click(screen.getByRole('button', { name: 'Open chat' }));
    expect(onOpen).toHaveBeenCalledTimes(1);
    expect(onContinue).not.toHaveBeenCalled();

    await user.click(screen.getByRole('button', { name: 'Continue with claude' }));
    expect(onContinue).toHaveBeenCalledTimes(1);
    expect(onOpen).toHaveBeenCalledTimes(1);
  });

  it('tells that continuing sends the next messages to the agent, and how to turn it off', () => {
    setup(saved({ agent: 'codex' }));

    expect(
      screen.getByText(
        "Your next messages go straight to codex. You can turn this off under Direct to External Agent in the chat's agent settings.",
      ),
    ).toBeVisible();
  });

  it('can start over with another conversation', async () => {
    const { onAnother, user } = setup(saved());

    await user.click(screen.getByRole('button', { name: 'Import another' }));

    expect(onAnother).toHaveBeenCalledTimes(1);
  });
});

describe('a conversation the agent cannot carry on', () => {
  it('says so instead of offering a button that would fail', () => {
    setup(saved({ continues: false }));

    expect(
      screen.getByText(
        "The folder it ran in is gone, so claude can't carry on from it. You can still read it here and keep talking in Myrm.",
      ),
    ).toBeVisible();
    expect(screen.queryByRole('button', { name: /^Continue with/ })).not.toBeInTheDocument();
    expect(screen.queryByText(/Your next messages go straight to/)).not.toBeInTheDocument();
    expect(screen.getByTestId('import-resume-btn')).toHaveTextContent('Open chat');
  });
});

describe('a conversation that was in Myrm already', () => {
  it('says nothing was added twice and does not claim to have removed secrets again', () => {
    setup(saved({ created: false }));

    expect(screen.getByText('It was already in Myrm, so nothing was added twice.')).toBeVisible();
    expect(screen.queryByText('Passwords and keys in it were removed.')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Continue with claude' })).toBeVisible();
  });

  it('says both when it also cannot be carried on', () => {
    setup(saved({ created: false, continues: false }));

    expect(screen.getByText('It was already in Myrm, so nothing was added twice.')).toBeVisible();
    expect(screen.getByText(/can't carry on from it/)).toBeVisible();
  });
});

describe('a conversation read from a file', () => {
  it('counts the rounds and has no agent to continue with', () => {
    setup(transcript(3));

    expect(screen.getByTestId('import-result-stats')).toHaveTextContent('3 rounds of conversation');
    expect(screen.getByText('Passwords and keys in it were removed.')).toBeVisible();
    expect(screen.queryByRole('button', { name: /^Continue with/ })).not.toBeInTheDocument();
  });

  it('counts one round in the singular', () => {
    setup(transcript(1));

    expect(screen.getByTestId('import-result-stats')).toHaveTextContent('1 round of conversation');
  });

  it('opens the chat from the one button it has', async () => {
    const { onOpen, user } = setup(transcript(2));

    await user.click(screen.getByTestId('import-resume-btn'));

    expect(onOpen).toHaveBeenCalledTimes(1);
  });
});

describe('in Chinese', () => {
  it('words the result and the choices in Chinese, with the agent named', () => {
    state.locale = 'zh';
    setup(saved({ agent: 'claude' }));

    expect(screen.getByText('会话已导入')).toBeVisible();
    expect(screen.getByRole('button', { name: '打开对话' })).toBeVisible();
    expect(screen.getByRole('button', { name: '用 claude 继续' })).toBeVisible();
    expect(screen.getByText('claude 可以从你停下的地方接着聊。')).toBeVisible();
  });

  it('counts the rounds of a file in Chinese', () => {
    state.locale = 'zh';
    setup(transcript(4));

    expect(screen.getByTestId('import-result-stats')).toHaveTextContent('共 4 轮对话');
  });
});
