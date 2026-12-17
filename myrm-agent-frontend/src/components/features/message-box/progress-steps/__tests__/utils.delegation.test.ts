import { describe, expect, it } from 'vitest';

import type { ProgressItem } from '@/store/chat/types';
import { getStepTitle, isDelegationToolLine } from '../utils';

const t = (key: string, values?: { agentName?: string }) => (values?.agentName ? `${key}|${values.agentName}` : key);

const delegationStep = (stepKey: string, overrides: Partial<ProgressItem> = {}): ProgressItem => ({
  step_key: stepKey,
  tool_name: 'delegate:claude',
  status: 'complete',
  ...overrides,
});

const toolLine = { items: [{ text: 'claude: Read — note.txt' }] };

describe('getStepTitle delegation steps', () => {
  it('words the delegation status line with the agent name', () => {
    expect(getStepTitle(delegationStep('delegation_claude_status'), t)).toBe('delegation|claude');
  });

  it.each([
    ['delegation_claude_session_expired', 'delegation_session_expired|claude'],
    ['delegation_claude_session_workspace_changed', 'delegation_session_workspace_changed|claude'],
    ['delegation_claude_history_relayed', 'delegation_history_relayed|claude'],
    ['delegation_claude_images_not_sent', 'delegation_images_not_sent|claude'],
    ['delegation_claude_roots_not_attached', 'delegation_roots_not_attached|claude'],
    ['delegation_claude_mcp_not_attached', 'delegation_mcp_not_attached|claude'],
    ['delegation_claude_mcp_not_connected', 'delegation_mcp_not_connected|claude'],
    ['delegation_claude_turn_limit', 'delegation_turn_limit|claude'],
    ['delegation_claude_max_tokens', 'delegation_max_tokens|claude'],
    ['delegation_claude_refusal', 'delegation_refusal|claude'],
    ['delegation_claude_unapproved_write', 'delegation_unapproved_write|claude'],
  ])('words the title-only notice %s from its step key alone', (stepKey, title) => {
    expect(getStepTitle(delegationStep(stepKey, { items: [] }), t)).toBe(title);
  });

  it('keeps agent names that contain underscores intact', () => {
    expect(getStepTitle(delegationStep('delegation_code_review_status'), t)).toBe('delegation|code_review');
    expect(getStepTitle(delegationStep('delegation_code_review_tool', toolLine), t)).toBe('claude: Read — note.txt');
    expect(getStepTitle(delegationStep('delegation_my_status_session_expired'), t)).toBe(
      'delegation_session_expired|my_status',
    );
    expect(getStepTitle(delegationStep('delegation_code_review_turn_limit'), t)).toBe(
      'delegation_turn_limit|code_review',
    );
    expect(getStepTitle(delegationStep('delegation_my_status_history_relayed'), t)).toBe(
      'delegation_history_relayed|my_status',
    );
    expect(getStepTitle(delegationStep('delegation_my_status_images_not_sent'), t)).toBe(
      'delegation_images_not_sent|my_status',
    );
    expect(getStepTitle(delegationStep('delegation_my_roots_roots_not_attached'), t)).toBe(
      'delegation_roots_not_attached|my_roots',
    );
    expect(getStepTitle(delegationStep('delegation_code_review_max_tokens'), t)).toBe(
      'delegation_max_tokens|code_review',
    );
    expect(getStepTitle(delegationStep('delegation_my_mcp_mcp_not_connected'), t)).toBe(
      'delegation_mcp_not_connected|my_mcp',
    );
  });

  it('titles a delegated tool call with its own line instead of the generic delegate tool name', () => {
    expect(getStepTitle(delegationStep('delegation_claude_tool', toolLine), t)).toBe('claude: Read — note.txt');
  });

  it('falls back to the generic title for a tool step without a text line', () => {
    const title = getStepTitle(delegationStep('delegation_claude_tool'), t);
    expect(title).not.toBe('claude: Read — note.txt');
    expect(title).not.toBe('');
  });

  it('leaves other step keys alone', () => {
    expect(getStepTitle({ step_key: 'delegation_overview', status: 'complete' }, t)).not.toContain('delegation|');
  });
});

describe('isDelegationToolLine', () => {
  it('is true only for a delegated tool step that carries its text line', () => {
    expect(isDelegationToolLine(delegationStep('delegation_claude_tool', toolLine))).toBe(true);
    expect(isDelegationToolLine(delegationStep('delegation_code_review_tool', toolLine))).toBe(true);
    expect(isDelegationToolLine(delegationStep('delegation_claude_tool'))).toBe(false);
    expect(isDelegationToolLine(delegationStep('delegation_claude_tool', { items: [] }))).toBe(false);
    expect(isDelegationToolLine(delegationStep('delegation_claude_status', toolLine))).toBe(false);
    expect(isDelegationToolLine({ step_key: 'bash_tool', ...toolLine })).toBe(false);
  });
});
