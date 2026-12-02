/** @vitest-environment jsdom */
/**
 * [INPUT]
 * - ../ApprovalDetails (real, with the real settings store)
 * - locales/{en,zh}.json (real copy, through the real next-intl translator)
 *
 * [OUTPUT]
 * - Test suite proving a script approval shows the overview of the script's tools beside the declared badges, and a
 *   card that carries no trace shows none
 *
 * [POS]
 * One card per script: the header keeps the union of what the providers declare, the overview below the reason says how
 * many tools and calls the script makes and, once opened, which.
 */

import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { ToolApprovalRequest } from '@/store/chat/types';
import useConfigStore from '@/store/useConfigStore';
import type { MockLocale } from '@/test-utils/realIntl';
import ApprovalDetails from '../ApprovalDetails';

const intl = vi.hoisted(() => ({ locale: 'en' as MockLocale }));

vi.mock('next-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => intl.locale));

const request = (extra: Partial<ToolApprovalRequest> = {}): ToolApprovalRequest => ({
  requestId: 'req-script',
  toolName: 'bash_code_execute_tool',
  toolInput: {},
  reason: 'Needs your approval',
  timeoutSeconds: 60,
  expiresAt: Math.floor(Date.now() / 1000) + 60,
  timeoutBehavior: 'deny',
  messageId: 'msg-1',
  displayMode: 'approval',
  chatId: 'chat-1',
  actionMode: 'agent',
  ...extra,
});

const TRACE: NonNullable<ToolApprovalRequest['ptcTrace']> = {
  tools: [
    { tool: 'mcp__shop__create_charge', calls: 1, spends: true, claims: {}, paths: [] },
    {
      tool: 'mcp__files__remove',
      calls: 2,
      spends: false,
      claims: { destructiveHint: true },
      paths: ['/home/me/notes/old.md'],
    },
  ],
  toolCount: 2,
  callCount: 3,
  highestRisk: 'spend',
  truncated: false,
};

const renderDetails = (extra: Partial<ToolApprovalRequest> = {}) =>
  render(
    <ApprovalDetails
      request={request(extra)}
      browserSession={null}
      shellCommand=""
      inputEntries={[]}
      isSaveSkill={false}
      isHighRiskIntercepted={false}
      hideVisualHighlight
      hideCompactPayload
    />,
  );

beforeEach(() => {
  intl.locale = 'en';
  act(() => useConfigStore.setState({ mcpConfigs: [], orgMcpConfigs: [] }));
});

afterEach(() => {
  cleanup();
});

describe('ApprovalDetails script overview', () => {
  it('shows the overview of a script below the reason, closed', () => {
    renderDetails({ ptcTrace: TRACE });

    const overview = screen.getByTestId('ptc-trace');
    expect(overview).toHaveTextContent('Calls 2 tools (3 calls)');
    expect(overview).toHaveTextContent('May spend money');
    expect(
      screen.getByText('Reason:').compareDocumentPosition(overview) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(screen.queryByText('/home/me/notes/old.md')).toBeNull();
  });

  it('lists the tools and their files once opened', () => {
    renderDetails({ ptcTrace: TRACE });

    fireEvent.click(screen.getByRole('button', { name: /Calls 2 tools/ }));

    expect(screen.getByText('/home/me/notes/old.md')).toBeInTheDocument();
    expect(screen.getAllByTestId('ptc-trace-tool')).toHaveLength(2);
  });

  it('keeps the union of what the providers declare in the header, apart from the overview', () => {
    renderDetails({ ptcTrace: TRACE, ptcAnnotations: { destructiveHint: true } });

    expect(screen.getAllByText('Declared destructive')).toHaveLength(1);
    expect(screen.getByTestId('ptc-trace')).not.toHaveTextContent('Declared destructive');
  });

  it('shows no overview for a card that carries no trace', () => {
    renderDetails({ ptcAnnotations: { openWorldHint: true } });

    expect(screen.queryByTestId('ptc-trace')).toBeNull();
    expect(screen.getByText('Declared external access')).toBeInTheDocument();
  });

  it('words the overview in Chinese', () => {
    intl.locale = 'zh';
    renderDetails({ ptcTrace: TRACE });

    expect(screen.getByTestId('ptc-trace')).toHaveTextContent('调用 2 个工具（共 3 次）');
  });
});
