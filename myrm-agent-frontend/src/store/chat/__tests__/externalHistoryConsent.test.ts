import { describe, expect, it } from 'vitest';
import { consentsToShareChat } from '../externalHistoryConsent';
import type { AgentConfig } from '../types';

const config = (overrides: Partial<AgentConfig>): AgentConfig => ({
  selectedSkillIds: [],
  selectedMcpNames: [],
  systemPrompt: '',
  useGlobalInstruction: true,
  ...overrides,
});

describe('consentsToShareChat', () => {
  const consent = { chatId: 'chat-1', agent: 'codex' };

  it('holds for the chat and the external agent the consent was given for', () => {
    expect(
      consentsToShareChat(config({ forceExternalAgent: 'codex', externalHistoryConsent: consent }), 'chat-1'),
    ).toBe(true);
  });

  it.each([
    ['another chat', config({ forceExternalAgent: 'codex', externalHistoryConsent: consent }), 'chat-2'],
    ['another agent', config({ forceExternalAgent: 'claude', externalHistoryConsent: consent }), 'chat-1'],
    ['no external agent', config({ externalHistoryConsent: consent }), 'chat-1'],
    ['no consent', config({ forceExternalAgent: 'codex' }), 'chat-1'],
    ['no chat yet', config({ forceExternalAgent: 'codex', externalHistoryConsent: consent }), undefined],
    ['no configuration', null, 'chat-1'],
  ])('does not hold for %s', (_case, subject, chatId) => {
    expect(consentsToShareChat(subject, chatId)).toBe(false);
  });
});
