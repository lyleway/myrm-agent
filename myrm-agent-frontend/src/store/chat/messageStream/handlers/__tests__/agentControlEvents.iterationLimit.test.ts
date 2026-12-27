/**
 * The iteration-limit progress row: the rounds a run used against its budget, worded from the locale files in the
 * reader's language, and carrying no fault side (a budget stop is a policy outcome, not a pipeline failure).
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';

import en from '../../../../../../locales/en.json';
import zh from '../../../../../../locales/zh.json';

vi.mock('@/lib/utils/toast', () => ({ toast: { error: vi.fn(), warning: vi.fn() } }));

vi.mock('@/lib/inspector/releaseTurnInspectorControls', () => ({
  releaseTurnInspectorControls: vi.fn(),
}));

vi.mock('../handlerDeps', () => ({
  AgentEventType: { ITERATION_LIMIT_REACHED: 'iteration_limit_reached' },
  findAssistantMessageIndex: vi.fn(() => 0),
}));

import { setGlobalTranslator } from '@/services/i18nToastService';
import type { StreamCtx } from '../../streamContext';
import { agentControlEvents } from '../agentControlEvents';

type Messages = Record<string, unknown>;

/** A translator over a real locale file, so the keys the handler asks for must exist there. */
function translatorFor(messages: Messages) {
  const lookup = (key: string): string | undefined => {
    const value = key.split('.').reduce<unknown>((node, part) => (node as Messages | undefined)?.[part], messages);
    return typeof value === 'string' ? value : undefined;
  };
  return Object.assign(
    (key: string, values?: Record<string, unknown>) =>
      (lookup(key) ?? key).replace(/\{(\w+)\}/g, (_, name: string) => String(values?.[name] ?? '')),
    { has: (key: string) => lookup(key) !== undefined },
  );
}

interface ProgressStep {
  step_key: string;
  status: string;
  items: Array<{ text: string }>;
}

async function progressStepFor(data: Record<string, unknown>): Promise<ProgressStep | undefined> {
  const progressSteps: ProgressStep[] = [];
  const state = {
    messages: [{ messageId: 'msg-1', chatId: 'c1', role: 'assistant', content: '', progressSteps }],
    messageAppeared: false,
    loading: true,
  };
  const ctx = {
    data: { type: 'iteration_limit_reached', messageId: 'msg-1', data },
    input: '',
    sources: undefined,
    added: true,
    recievedMessage: '',
    state,
    actions: { setMessages: vi.fn((updater: (s: typeof state) => void) => updater(state)) },
  } as unknown as StreamCtx;

  await agentControlEvents(ctx);
  return progressSteps.at(-1);
}

describe.each([
  { locale: 'en', messages: en as Messages, text: '24/25 rounds used, wrapped up' },
  { locale: 'zh', messages: zh as Messages, text: '已用 24/25 轮，已收尾' },
])('ITERATION_LIMIT_REACHED in $locale', ({ messages, text }) => {
  beforeEach(() => {
    setGlobalTranslator(translatorFor(messages));
  });

  it('shows the rounds used against the budget, with no fault side', async () => {
    const step = await progressStepFor({ rounds_used: 24, round_budget: 25 });

    expect(step).toMatchObject({
      step_key: 'iteration_limit_reached',
      status: 'warning',
      items: [{ text }],
    });
    expect(step).not.toHaveProperty('fault_side');
  });
});
