import { describe, expect, it } from 'vitest';

import en from '../../../../../../../locales/en.json';
import zh from '../../../../../../../locales/zh.json';

/** The OpenCode fact states the permission policy the app writes and the precedence enterprise-managed settings keep
 * over it. It makes no promise that OpenCode's questions are refused: the agent's contract records that effect as
 * unverified on the real binary. */
describe.each([
  [
    'en',
    en,
    /OpenCode is made to ask before each action/,
    /enterprise-managed settings say otherwise, they take precedence/,
    /refus/,
  ],
  ['zh', zh, /每个动作前都让 OpenCode 询问/, /企业统一设置另有规定时，以企业设置为准/, /拒绝/],
] as const)('the OpenCode fact in %s', (_, bundle, askFirst, precedence, refusal) => {
  const fact = bundle.settings.developer.externalAgents.facts.opencode;

  it('says what the app writes and that enterprise settings take precedence over it', () => {
    expect(fact).toMatch(askFirst);
    expect(fact).toMatch(precedence);
  });

  it('promises no refusal of OpenCode questions', () => {
    expect(fact).not.toMatch(refusal);
  });
});
