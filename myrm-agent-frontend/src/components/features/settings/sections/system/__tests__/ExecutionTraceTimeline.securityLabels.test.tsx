/** @vitest-environment jsdom */
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ExecutionTrace } from '@/services/statistics';

const stableT = (key: string) => key;

vi.mock('next-intl', () => ({
  useTranslations: () => stableT,
  useLocale: () => 'en',
}));

vi.mock('@/store/useChatStore', () => ({
  default: (selector: (state: unknown) => unknown) => selector({ activeSessionAnalyticsMessageId: null, messages: [] }),
}));

vi.mock('@/services/statistics', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/services/statistics')>();
  return {
    ...actual,
    getSessionExecutionTrace: vi.fn(),
  };
});

vi.mock('@/components/features/message-actions/SaveEvalCase', () => ({
  default: () => null,
}));

vi.mock('@/components/features/memory/replay/SessionReplayPlayer', () => ({
  default: () => null,
}));

import { getSessionExecutionTrace } from '@/services/statistics';
import ExecutionTraceTimeline from '../ExecutionTraceTimeline';

const mockedGetTrace = vi.mocked(getSessionExecutionTrace);

function baseTrace(overrides?: Partial<ExecutionTrace>): ExecutionTrace {
  return {
    session_id: 'sess-1',
    metadata: { user_id: null, agent_id: null, task_type: null, trace_id: null },
    outcome: 'success',
    start_time: 1000,
    end_time: 1003,
    duration_ms: 3000,
    task_input: 'run pwd',
    output: 'done',
    tool_calls: [
      {
        sequence: 1,
        tool_name: 'bash',
        start_time: 1000,
        end_time: 1002,
        duration_ms: 2000,
        success: true,
        error: null,
        tool_call_id: 'call-1',
      },
    ],
    llm_calls: [],
    errors: [],
    human_feedback: [],
    memory_events: [],
    total_events: 2,
    total_tokens: 0,
    ...overrides,
  };
}

async function renderTrace(trace: ExecutionTrace) {
  mockedGetTrace.mockResolvedValue(trace);
  const utils = render(<ExecutionTraceTimeline sessionId="sess-1" />);
  await screen.findByText('bash');
  return utils;
}

describe('ExecutionTraceTimeline tool call security labels', () => {
  it('renders the critical rose chip when a tool call carries a DENY label', async () => {
    const trace = baseTrace({
      tool_calls: [
        {
          sequence: 1,
          tool_name: 'bash',
          start_time: 1000,
          end_time: 1002,
          duration_ms: 2000,
          success: true,
          error: null,
          tool_call_id: 'call-1',
          security_labels: [{ decision: 'DENY', reason: 'rm -rf blocked', tainted: true, ts: 1000.5 }],
        },
      ],
    });
    await renderTrace(trace);

    const flag = screen.getByText('securityFlag');
    expect(flag.className).toContain('bg-rose-500/10');
    expect(flag.getAttribute('title')).toContain('rm -rf blocked');
  });

  it('paints the non-critical amber chip for a plain security label without deny/taint', async () => {
    const trace = baseTrace({
      tool_calls: [
        {
          sequence: 1,
          tool_name: 'bash',
          start_time: 1000,
          end_time: 1002,
          duration_ms: 2000,
          success: true,
          error: null,
          tool_call_id: 'call-1',
          security_labels: [{ decision: 'ALLOW', reason: 'low risk', tainted: false, ts: 1000.5 }],
        },
      ],
    });
    await renderTrace(trace);

    const flag = screen.getByText('securityFlag');
    expect(flag.className).toContain('bg-amber-500/10');
  });

  it('shows no security chip when the tool call has no security labels', async () => {
    await renderTrace(baseTrace());
    expect(screen.queryByText('securityFlag')).not.toBeInTheDocument();
  });

  it('renders decision + reason detail after expanding the tool call', async () => {
    const trace = baseTrace({
      tool_calls: [
        {
          sequence: 1,
          tool_name: 'bash',
          start_time: 1000,
          end_time: 1002,
          duration_ms: 2000,
          success: true,
          error: null,
          tool_call_id: 'call-1',
          security_labels: [{ decision: 'DENY', reason: 'destructive path blocked', tainted: true, ts: 1000.5 }],
        },
      ],
    });
    await renderTrace(trace);

    await userEvent.click(screen.getByRole('button', { name: /bash/ }));
    expect(screen.getByText('securityLabels')).toBeInTheDocument();
    expect(screen.getByText('DENY')).toBeInTheDocument();
    expect(screen.getByText('destructive path blocked')).toBeInTheDocument();
  });

  it('renders context injection and memory events when trace includes memory_events', async () => {
    const trace = baseTrace({
      memory_events: [
        {
          id: 'mem-1',
          phase: 'recall',
          status: 'success',
          timestamp: 1000.2,
          title: 'Project Architecture Preferences',
          summary: 'Injected Next.js App Router rules into prompt',
          target_kind: 'system_memory',
          target_id: 'tgt-1',
          influence_count: 3,
        },
      ],
    });
    await renderTrace(trace);

    expect(screen.getByText('Project Architecture Preferences')).toBeInTheDocument();
    expect(screen.getByText('Injected Next.js App Router rules into prompt')).toBeInTheDocument();
    expect(screen.getByText('influenceCount')).toBeInTheDocument();
  });

  it('labels the experience wizard entry and the plugin state section from translations', async () => {
    await renderTrace(baseTrace({ custom_states: { demo_plugin: { phase: 'ready' } } }));

    expect(screen.getByTitle('experienceWizardTitle')).toBeInTheDocument();
    expect(screen.getByText('experienceWizardButton')).toBeInTheDocument();
    expect(screen.getByText('pluginStateTitle')).toBeInTheDocument();
  });

  it('renders anomaly banners with critical and warning styles when anomalies exist', async () => {
    const trace = baseTrace({
      anomalies: [
        {
          anomaly_type: 'tool_loop',
          severity: 'critical',
          message: 'Tool bash failed or repeated consecutively 3 times.',
          tool_name: 'bash',
          step_sequence: 1,
        },
        {
          anomaly_type: 'retry_backoff',
          severity: 'warning',
          message: 'Model provider experienced retries/backoff (max attempt: 2).',
        },
      ],
    });
    await renderTrace(trace);
    expect(screen.getByText(/tool loop/i)).toBeInTheDocument();
    expect(screen.getByText(/retry backoff/i)).toBeInTheDocument();
    expect(screen.getByText('Tool bash failed or repeated consecutively 3 times.')).toBeInTheDocument();
    expect(screen.getByText('Model provider experienced retries/backoff (max attempt: 2).')).toBeInTheDocument();
  });
});
