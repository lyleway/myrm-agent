/** @vitest-environment jsdom */
import type { ComponentProps } from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const stableT = (key: string) => key;

vi.mock('use-intl', () => ({
  useTranslations: () => stableT,
  useLocale: () => 'en',
}));

// The real timeline renders replay / export / tool-call buttons; one button stands in for all of them.
vi.mock('@/components/features/settings/sections/system/ExecutionTraceTimeline', () => ({
  default: () => (
    <div data-testid="mock-trace-timeline">
      <button type="button">replay</button>
    </div>
  ),
}));

import type { UnifiedRun } from '@/services/runs';
import { RunRow } from '../RunRow';

const t = stableT as unknown as ComponentProps<typeof RunRow>['t'];

function makeRun(overrides: Partial<UnifiedRun> = {}): UnifiedRun {
  return {
    id: 'cron:job-1:run-1',
    source: 'cron',
    status: 'ok',
    title: 'Daily AI digest',
    started_at: new Date().toISOString(),
    finished_at: new Date().toISOString(),
    duration_ms: 1200,
    error: null,
    summary: 'Done',
    output: null,
    metadata: null,
    agent_id: 'agent-1',
    job_id: 'job-1',
    task_id: null,
    has_execution_steps: false,
    stop_reason: null,
    ...overrides,
  };
}

function renderRow(run: UnifiedRun) {
  return render(<RunRow run={run} t={t} />);
}

function makeStopReason(overrides: Partial<NonNullable<UnifiedRun['stop_reason']>>): UnifiedRun['stop_reason'] {
  return { code: 'error', category: 'error', message: 'boom', detail: null, ...overrides };
}

// The mocked translator echoes keys, so each status word shows up as the key it is read from.
const STATUS_WORDS: Array<[UnifiedRun['status'], string]> = [
  ['running', 'filterRunning'],
  ['ok', 'filterOk'],
  ['error', 'filterError'],
  ['skipped', 'runSkipped'],
  ['cancelled', 'stopReasonCancelled'],
  ['timed_out', 'stopReasonTimedOut'],
  ['circuit_break', 'runCircuitBreak'],
];

function header(title: string | RegExp) {
  return screen.getByRole('button', { name: title });
}

describe('RunRow', () => {
  describe('title', () => {
    it('shows a cron run under its job name', () => {
      renderRow(makeRun({ title: 'Daily AI digest' }));

      expect(screen.getByText('Daily AI digest')).toBeInTheDocument();
    });

    it('shows the heartbeat run under its title, not under the job reserved stored name', () => {
      renderRow(makeRun({ title: '__heartbeat__' }));

      expect(screen.getByText('title')).toBeInTheDocument();
      expect(screen.queryByText('__heartbeat__')).not.toBeInTheDocument();
    });

    it('leaves the title of a run from another source as it is', () => {
      renderRow(makeRun({ source: 'kanban', title: '__heartbeat__', job_id: null, task_id: 'task-1' }));

      expect(screen.getByText('__heartbeat__')).toBeInTheDocument();
    });
  });

  it('renders no button for a run that has nothing to expand', () => {
    renderRow(makeRun());

    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it('toggles from its header and tells assistive tech which region it controls', async () => {
    renderRow(makeRun({ output: 'digest output' }));

    const toggle = header(/Daily AI digest/);
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(toggle).not.toHaveAttribute('aria-controls');

    await userEvent.click(toggle);

    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    const region = document.getElementById(toggle.getAttribute('aria-controls') ?? '');
    expect(region).toContainElement(screen.getByText('digest output'));

    await userEvent.click(toggle);

    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByText('digest output')).not.toBeInTheDocument();
  });

  it('keeps the row open when the expanded output is clicked', async () => {
    renderRow(makeRun({ output: 'digest output' }));

    await userEvent.click(header(/Daily AI digest/));
    await userEvent.click(screen.getByText('digest output'));

    expect(screen.getByText('digest output')).toBeInTheDocument();
    expect(header(/Daily AI digest/)).toHaveAttribute('aria-expanded', 'true');
  });

  it('keeps the row open when a control inside the execution trace is clicked', async () => {
    renderRow(makeRun({ source: 'kanban', title: 'Summarize repo', task_id: 'task-1', job_id: null }));

    await userEvent.click(header(/Summarize repo/));
    await userEvent.click(await screen.findByRole('button', { name: 'replay' }));

    expect(screen.getByTestId('mock-trace-timeline')).toBeInTheDocument();
    expect(header(/Summarize repo/)).toHaveAttribute('aria-expanded', 'true');
  });

  it('opens and closes from the keyboard with Enter and Space', async () => {
    renderRow(makeRun({ output: 'digest output' }));

    const toggle = header(/Daily AI digest/);
    toggle.focus();

    await userEvent.keyboard('{Enter}');
    expect(toggle).toHaveAttribute('aria-expanded', 'true');

    await userEvent.keyboard(' ');
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
  });

  it('shows when the run started through the shared locale-aware formatter', () => {
    renderRow(makeRun({ started_at: new Date(Date.now() - 5 * 60_000).toISOString() }));

    expect(screen.getByText('5 minutes ago')).toBeInTheDocument();
  });

  it('reads a start ahead of this device clock as now, never as a future time', () => {
    renderRow(makeRun({ started_at: new Date(Date.now() + 3_000).toISOString() }));

    expect(screen.getByText('now')).toBeInTheDocument();
    expect(screen.queryByText(/^in \d/)).not.toBeInTheDocument();
  });

  it.each(STATUS_WORDS)('renders status %s with an icon and a screen-reader status word', (status, word) => {
    const { container } = renderRow(makeRun({ status, source: 'background', duration_ms: null }));

    expect(container.querySelectorAll('svg')).toHaveLength(1);
    expect(screen.getByText(word)).toHaveClass('sr-only');
  });

  it('shows the error text once when the stop reason only repeats it', async () => {
    renderRow(makeRun({ status: 'error', error: 'boom', stop_reason: makeStopReason({ message: ' boom ' }) }));

    await userEvent.click(header(/Daily AI digest/));

    expect(screen.getAllByText('boom')).toHaveLength(1);
    expect(screen.getByText('stopReasonError')).toBeInTheDocument();
  });

  it('keeps a stop reason message that adds to the error text', async () => {
    renderRow(
      makeRun({
        status: 'error',
        error: 'boom',
        stop_reason: makeStopReason({ message: 'Iteration limit reached (3 iterations)' }),
      }),
    );

    await userEvent.click(header(/Daily AI digest/));

    expect(screen.getByText('boom')).toBeInTheDocument();
    expect(screen.getByText('Iteration limit reached (3 iterations)')).toBeInTheDocument();
  });

  it('shows the stop reason message once when the run recorded no error text', async () => {
    renderRow(
      makeRun({
        status: 'cancelled',
        error: null,
        stop_reason: makeStopReason({ code: 'user_cancelled', category: 'cancelled', message: 'Stopped by user' }),
      }),
    );
    expect(screen.getByText('Stopped by user')).toBeInTheDocument();

    await userEvent.click(header(/Daily AI digest/));

    expect(screen.getAllByText('Stopped by user')).toHaveLength(1);
  });

  it('labels a progress step only by what the run recorded for it', async () => {
    renderRow(
      makeRun({
        has_execution_steps: true,
        metadata: { progressSteps: [{ error: 'boom' }, { tool_name: 'web_search' }] },
      }),
    );

    await userEvent.click(header(/Daily AI digest/));

    expect(screen.getByText('web_search')).toBeInTheDocument();
    expect(screen.queryByText(/^step \d+$/)).not.toBeInTheDocument();
  });

  it('labels a progress note step by its note and a tool step by its tool', async () => {
    renderRow(
      makeRun({
        has_execution_steps: true,
        metadata: {
          progressSteps: [
            { step_key: 'heartbeat', items: [{ text: 'Step 2/5: Parsing data' }] },
            { tool_name: 'web_search', step_key: 'tool_call', items: [{ text: 'query' }] },
            { step_key: 'planning' },
          ],
        },
      }),
    );

    await userEvent.click(header(/Daily AI digest/));

    expect(screen.getByText('Step 2/5: Parsing data')).toBeInTheDocument();
    expect(screen.getByText('web_search')).toBeInTheDocument();
    expect(screen.getByText('planning')).toBeInTheDocument();
    expect(screen.queryByText('heartbeat')).not.toBeInTheDocument();
    expect(screen.queryByText('query')).not.toBeInTheDocument();
  });

  describe('circuit break', () => {
    // The loop guard's message quotes the tool call it stopped.
    const LOOP_GUARD_TEXT = 'RUNAWAY_CIRCUIT_BREAKER: web_search repeated 5 times with {"q":"weather"}';

    it('reads in the cron panel wording, never in the loop guard text', async () => {
      renderRow(
        makeRun({
          status: 'circuit_break',
          error: LOOP_GUARD_TEXT,
          stop_reason: makeStopReason({ message: LOOP_GUARD_TEXT }),
        }),
      );

      expect(screen.getByText('circuitBreakBanner')).toBeInTheDocument();
      expect(screen.queryByText(/RUNAWAY_CIRCUIT_BREAKER/)).not.toBeInTheDocument();

      await userEvent.click(header(/Daily AI digest/));

      expect(screen.getByText('circuitBreakTitle')).toBeInTheDocument();
      expect(screen.getByText('circuitBreakDesc')).toBeInTheDocument();
      expect(screen.queryByText('circuitBreakBanner')).not.toBeInTheDocument();
      expect(screen.queryByText(/RUNAWAY_CIRCUIT_BREAKER/)).not.toBeInTheDocument();
      expect(screen.queryByText('stopReasonError')).not.toBeInTheDocument();
    });

    it('explains itself in the collapsed row even when the run recorded no error text', () => {
      renderRow(makeRun({ status: 'circuit_break', error: null, stop_reason: null, summary: 'partial digest' }));

      expect(screen.getByText('circuitBreakBanner')).toBeInTheDocument();
      expect(screen.queryByText('partial digest')).not.toBeInTheDocument();
    });

    it('leaves an ordinary failure with its own error text', async () => {
      renderRow(makeRun({ status: 'error', error: 'boom' }));

      expect(screen.queryByText('circuitBreakBanner')).not.toBeInTheDocument();
      await userEvent.click(header(/Daily AI digest/));
      expect(screen.queryByText('circuitBreakTitle')).not.toBeInTheDocument();
      expect(screen.getByText('boom')).toBeInTheDocument();
    });
  });
});
