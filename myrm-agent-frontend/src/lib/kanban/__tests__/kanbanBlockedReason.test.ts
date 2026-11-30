import { describe, expect, it } from 'vitest';
import blockedReasons from '@shared/config/kanban_blocked_reasons.json';
import { blockedReasonText } from '../kanbanBlockedReason';

const translate = (key: string): string => `translated:${key}`;

describe('blockedReasonText', () => {
  it('shows the interface-language text for a dependency whose merge failed', () => {
    expect(blockedReasonText(blockedReasons.parentMergeFailed, translate)).toBe(
      'translated:blockedReason.parentMergeFailed',
    );
  });

  it('shows the interface-language text for a task whose working folder is too broad', () => {
    expect(blockedReasonText(blockedReasons.workdirTooBroad, translate)).toBe(
      'translated:blockedReason.workdirTooBroad',
    );
  });

  it('shows the interface-language text for a task waiting on the usage limit and for a batch pause', () => {
    expect(blockedReasonText(blockedReasons.usageLimit, translate)).toBe('translated:blockedReason.usageLimit');
    expect(blockedReasonText(blockedReasons.batchPause, translate)).toBe('translated:blockedReason.batchPause');
  });

  it('shows the interface-language text for a task held because an action needs approval while no one is watching', () => {
    expect(blockedReasonText(blockedReasons.approvalNeeded, translate)).toBe('translated:blockedReason.approvalNeeded');
  });

  it('shows the interface-language text for a task held because a step only the user may approve came up while no one is watching', () => {
    expect(blockedReasonText(blockedReasons.personApprovalNeeded, translate)).toBe(
      'translated:blockedReason.personApprovalNeeded',
    );
  });

  it('shows the interface-language text for a task held because the browser needs a person while no one is watching', () => {
    expect(blockedReasonText(blockedReasons.takeoverNeeded, translate)).toBe('translated:blockedReason.takeoverNeeded');
  });

  it.each([
    'externalAgentUnanswered',
    'externalAgentSignInNeeded',
    'externalAgentUnavailable',
    'externalAgentDenied',
    'externalAgentReposNotOpened',
  ] as const)('shows the interface-language text for a task held because the external agent %s', (reason) => {
    expect(blockedReasonText(blockedReasons[reason], translate)).toBe(`translated:blockedReason.${reason}`);
  });

  it('returns a reason it does not know exactly as written', () => {
    expect(blockedReasonText('Budget exhausted after 12 turns', translate)).toBe('Budget exhausted after 12 turns');
  });

  it('does not treat an inherited object key as a known reason', () => {
    expect(blockedReasonText('constructor', translate)).toBe('constructor');
  });
});
