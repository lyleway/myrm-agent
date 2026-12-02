/** @vitest-environment jsdom */
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const stableT = (key: string) => key;

vi.mock('next-intl', () => ({
  useTranslations: () => stableT,
  useLocale: () => 'en',
}));

vi.mock('@/store/useChatStore', () => ({
  default: (selector: (state: unknown) => unknown) => selector({ sendMessage: vi.fn(), messages: [] }),
}));

import ProgressSteps from '../ProgressSteps';
import type { ProgressItem } from '@/store/chat/types';

const LINE = 'claude: Read — note.txt';

const toolStep = (overrides: Partial<ProgressItem> = {}): ProgressItem => ({
  step_key: 'delegation_claude_tool',
  tool_name: 'delegate:claude',
  tool_call_id: 'toolu_1',
  items: [{ text: LINE }],
  status: 'complete',
  ...overrides,
});

const open = async (steps: ProgressItem[]) => {
  render(<ProgressSteps messageId="m-1" steps={steps} loading={false} />);
  await userEvent.click(screen.getByTestId('progress-steps-toggle'));
};

describe('ProgressSteps delegated external agent steps', () => {
  it('shows a delegated tool call once, as the step title', async () => {
    await open([toolStep()]);
    expect(screen.getAllByText(LINE)).toHaveLength(1);
  });

  it('keeps every tool call of the turn as its own line', async () => {
    await open([toolStep(), toolStep({ tool_call_id: 'toolu_2', items: [{ text: 'claude: Bash — ls' }] })]);
    expect(screen.getAllByText(LINE)).toHaveLength(1);
    expect(screen.getAllByText('claude: Bash — ls')).toHaveLength(1);
  });

  describe('a helper agent the delegated agent started', () => {
    const HELPER_LINE = 'claude: Agent — read the note';
    const lineOf = (text: string) => screen.getByText(text).closest('.group') as HTMLElement;

    it('shows what the helper did under the call that started it', async () => {
      await open([
        toolStep({ tool_call_id: 'toolu_agent', items: [{ text: HELPER_LINE }] }),
        toolStep({ tool_call_id: 'toolu_read', parent_step_key: 'toolu_agent' }),
      ]);

      expect(lineOf(HELPER_LINE)).toContainElement(lineOf(LINE));
    });

    it('keeps a call that names no parent beside the others', async () => {
      await open([
        toolStep({ tool_call_id: 'toolu_agent', items: [{ text: HELPER_LINE }] }),
        toolStep({ tool_call_id: 'toolu_read' }),
      ]);

      expect(lineOf(HELPER_LINE)).not.toContainElement(lineOf(LINE));
    });
  });

  it('shows what the agent itself reported, such as how long it has been working, in the status line body', async () => {
    await open([
      {
        step_key: 'delegation_claude_status',
        tool_name: 'delegate:claude',
        items: [{ text: '1m 05s' }],
        status: 'complete',
      },
    ]);
    expect(screen.getByText('1m 05s')).toBeInTheDocument();
    expect(screen.getByText('delegation')).toBeInTheDocument();
  });

  it('words a status line without any text of its own by its title alone', async () => {
    await open([{ step_key: 'delegation_claude_status', tool_name: 'delegate:claude', items: [], status: 'complete' }]);
    expect(screen.getByText('delegation')).toBeInTheDocument();
    expect(screen.queryByText(/claude:/)).not.toBeInTheDocument();
  });

  it.each([
    'session_expired',
    'history_relayed',
    'images_not_sent',
    'roots_not_attached',
    'mcp_not_attached',
    'mcp_not_connected',
    'turn_limit',
    'max_tokens',
    'refusal',
  ])('renders the %s notice as a title-only step', async (kind) => {
    await open([
      { step_key: `delegation_claude_${kind}`, tool_name: 'delegate:claude', items: [], status: 'complete' },
    ]);
    expect(screen.getByText(`delegation_${kind}`)).toBeInTheDocument();
  });

  it('still shows the error of a failed delegated tool call', async () => {
    await open([toolStep({ status: 'error', error: 'Permission denied' })]);
    expect(screen.getAllByText(LINE)).toHaveLength(1);
    expect(screen.getByText('Permission denied')).toBeInTheDocument();
  });

  describe('a tool call that has no result', () => {
    it('is in flight while the turn runs, and says nothing of an interruption', async () => {
      render(<ProgressSteps messageId="m-1" steps={[toolStep({ status: undefined })]} loading />);
      await userEvent.click(screen.getByTestId('progress-steps-toggle'));

      expect(screen.getAllByText(LINE)).toHaveLength(1);
      expect(screen.queryByText('toolInterrupted')).not.toBeInTheDocument();
    });

    it('is shown as interrupted once the turn is over, so it does not pass for a finished call', async () => {
      await open([toolStep({ status: undefined })]);

      expect(screen.getAllByText(LINE)).toHaveLength(1);
      expect(screen.getByText('toolInterrupted')).toBeInTheDocument();
    });

    it('turns the collapsed summary amber when it is the last step, and not when the call finished', () => {
      const amber = '.border-amber-500';
      const cut = render(<ProgressSteps messageId="m-1" steps={[toolStep({ status: undefined })]} loading={false} />);
      expect(cut.container.querySelector(amber)).not.toBeNull();
      cut.unmount();

      const finished = render(<ProgressSteps messageId="m-2" steps={[toolStep()]} loading={false} />);
      expect(finished.container.querySelector(amber)).toBeNull();
    });
  });
});
