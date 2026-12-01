/**
 * A `context_reference_warning` event reaches the user as one warning toast in the language of the page: the server
 * sends a code and the numbers behind it, the locale files word it (through the real ICU translator, so a placeholder the
 * server does not fill shows up as a wrong sentence), and the turn goes on.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { mockToastWarning } = vi.hoisted(() => ({ mockToastWarning: vi.fn() }));

vi.mock('@/lib/utils/toast', () => ({ toast: { warning: mockToastWarning } }));

vi.mock('../handlerDeps', async () => {
  const { getContextReferenceWarningMessage } = await import('../../streamHelpers');
  return {
    AgentEventType: { CONTEXT_REFERENCE_WARNING: 'context_reference_warning' },
    getContextReferenceWarningMessage,
  };
});

import { installGlobalTranslator, type TestLocale } from '@/test-utils/globalTranslator';
import { agentControlEvents } from '../agentControlEvents';
import type { StreamCtx } from '../../streamContext';

function warning(code: string, params: Record<string, number> = {}): StreamCtx {
  return {
    data: { type: 'context_reference_warning', messageId: 'msg-1', data: { code, params } } as never,
    input: '',
    sources: undefined,
    added: false,
    recievedMessage: 'answer so far',
    state: { chatId: 'chat-1', messages: [] } as never,
    actions: {} as never,
    files: [],
  };
}

const REFERENCE_LIMIT = { limit: 10, total: 12, skipped: 2 };
const OVER_BUDGET = { tokens: 9000, limit: 8000, percent: 25 };

const SENTENCES: Record<TestLocale, [code: string, params: Record<string, number>, sentence: string][]> = {
  en: [
    ['reference_limit', REFERENCE_LIMIT, 'Only the first 10 of 12 references were read; 2 skipped'],
    ['workspace_unavailable', {}, 'Workspace unavailable; file and workspace references were skipped'],
    [
      'injection_over_budget',
      OVER_BUDGET,
      'Referenced content is about 9000 tokens, over 25% of the context window (8000 tokens)',
    ],
    ['a_code_without_wording', {}, 'Some references could not be fully included in this message'],
    ['constructor', {}, 'Some references could not be fully included in this message'],
  ],
  zh: [
    ['reference_limit', REFERENCE_LIMIT, '仅读取了前 10 个引用（共 12 个），其余 2 个已跳过'],
    ['workspace_unavailable', {}, '工作区不可用，文件和工作区引用已被跳过'],
    ['injection_over_budget', OVER_BUDGET, '引用内容约 9000 个 token，超过模型上下文窗口的 25%（8000 个 token）'],
    ['a_code_without_wording', {}, '部分引用未能完整加入本条消息'],
    ['constructor', {}, '部分引用未能完整加入本条消息'],
  ],
};

describe.each(['en', 'zh'] as const)('context_reference_warning in %s', (locale) => {
  beforeEach(async () => {
    mockToastWarning.mockClear();
    await installGlobalTranslator(locale);
  });

  it.each(SENTENCES[locale])('words the code %s with its numbers', async (code, params, sentence) => {
    await agentControlEvents(warning(code, params));

    expect(mockToastWarning).toHaveBeenCalledExactlyOnceWith(sentence, { duration: 6000 });
  });

  it('keeps the turn state the stream has built so far', async () => {
    const turn = await agentControlEvents(warning('workspace_unavailable'));

    expect(turn).toEqual({ added: false, recievedMessage: 'answer so far', meta: undefined });
  });
});
