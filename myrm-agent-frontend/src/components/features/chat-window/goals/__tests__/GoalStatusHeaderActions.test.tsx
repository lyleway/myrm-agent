import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import type { ComponentProps } from 'react';
import { GoalStatusHeader } from '../GoalStatusHeader';
import { GOAL_STATUSES, type GoalState, type GoalStatus } from '../goalStatusTypes';

vi.mock('@/components/features/checkpoint/TaskAirbagCapsule', () => ({ TaskAirbagCapsule: () => null }));

const t = ((key: string) => key) as ComponentProps<typeof GoalStatusHeader>['t'];

function renderHeader(status: GoalState['status'], overrides: Partial<ComponentProps<typeof GoalStatusHeader>> = {}) {
  const onPause = vi.fn();
  const onAction = vi.fn();
  const goal: GoalState = { goalId: 'g1', objective: 'Ship it', status, tokensUsed: 0, timeUsedSeconds: 0 };
  render(
    <GoalStatusHeader
      goal={goal}
      gitBranch={null}
      isWarning={false}
      isCritical={false}
      etaSeconds={null}
      hasSufficientData
      displayReason={undefined}
      queueCount={0}
      onToggleExpand={vi.fn()}
      onPause={onPause}
      pendingAction={null}
      onAction={onAction}
      t={t}
      {...overrides}
    />,
  );
  return { onPause, onAction };
}

describe('GoalStatusHeader pause control', () => {
  it('lets the user pause a goal that is waiting for its usage limit to reset', () => {
    const { onPause, onAction } = renderHeader('wait');

    const trigger = screen.getByTestId('goal-pause-trigger');
    expect(trigger.getAttribute('aria-label')).toBe('pauseDialogTitle');
    fireEvent.click(trigger);

    expect(onPause).toHaveBeenCalledTimes(1);
    expect(onAction).not.toHaveBeenCalled();
  });

  it('names every icon-only action of a waiting goal', () => {
    const { onAction } = renderHeader('wait');

    fireEvent.click(screen.getByRole('button', { name: 'usageLimitResume' }));
    fireEvent.click(screen.getByRole('button', { name: 'cancel' }));

    expect(onAction.mock.calls).toEqual([['unwait'], ['cancel']]);
  });

  it('keeps the pause control for an active goal', () => {
    renderHeader('active');

    expect(screen.getByTestId('goal-pause-trigger')).toBeTruthy();
  });

  it('offers resume instead of pause once the goal is paused', () => {
    renderHeader('paused');

    expect(screen.queryByTestId('goal-pause-trigger')).toBeNull();
  });

  it('hides every control for a finished goal', () => {
    renderHeader('complete');

    expect(screen.queryByTestId('goal-pause-trigger')).toBeNull();
  });
});

/**
 * The controls a goal offers in each status, as the user should see them. A review goal offers no "resume" (that
 * would skip the review), a finished goal offers nothing, and a goal that is queued or waits for approval can only
 * be cancelled: the server refuses the rest, so the header does not offer it.
 */
const OFFERED: Record<GoalStatus, { restart: 'resume' | 'unwait' | null; pause: boolean; cancel: boolean }> = {
  queued: { restart: null, pause: false, cancel: true },
  active: { restart: null, pause: true, cancel: true },
  pending_approval: { restart: null, pause: false, cancel: true },
  paused: { restart: 'resume', pause: false, cancel: true },
  wait: { restart: 'unwait', pause: true, cancel: true },
  budget_limited: { restart: 'resume', pause: false, cancel: true },
  complete: { restart: null, pause: false, cancel: false },
  cancelled: { restart: null, pause: false, cancel: false },
  needs_human_review: { restart: null, pause: false, cancel: true },
};

describe('GoalStatusHeader controls follow what the server takes', () => {
  it('covers every status of a goal', () => {
    expect(Object.keys(OFFERED).sort()).toEqual([...GOAL_STATUSES].sort());
  });

  it.each(GOAL_STATUSES)('offers a %s goal exactly the controls it can use', (status) => {
    const { onAction } = renderHeader(status);
    const expected = OFFERED[status];

    expect(screen.queryByRole('button', { name: 'usageLimitResume' }) !== null).toBe(expected.restart !== null);
    expect(screen.queryByTestId('goal-pause-trigger') !== null).toBe(expected.pause);
    expect(screen.queryByRole('button', { name: 'cancel' }) !== null).toBe(expected.cancel);

    if (expected.restart) {
      fireEvent.click(screen.getByRole('button', { name: 'usageLimitResume' }));
      expect(onAction).toHaveBeenCalledWith(expected.restart);
    }
  });
});

describe('GoalStatusHeader while a control is still out', () => {
  it.each(['active', 'wait', 'paused'] as const)(
    'holds every control of a %s goal until the server answered',
    (status) => {
      const { onPause, onAction } = renderHeader(status, { pendingAction: 'resume' });

      const controls = screen.getAllByRole('button').filter((button) => button.getAttribute('aria-label'));
      expect(controls.length).toBeGreaterThanOrEqual(2);
      for (const control of controls) {
        expect(control).toBeDisabled();
        fireEvent.click(control);
      }

      expect(onPause).not.toHaveBeenCalled();
      expect(onAction).not.toHaveBeenCalled();
    },
  );
});
