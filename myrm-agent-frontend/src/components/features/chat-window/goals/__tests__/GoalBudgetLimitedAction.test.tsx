// @vitest-environment jsdom
/**
 * "Add tokens and resume" tops the budget of the goal on screen up once, then puts the goal back to work.
 *
 * Real scenario: the goal ran out of budget; the user presses the button twice in a row. The tokens are added once,
 * and when the goal on screen was replaced meanwhile the user is told so instead of resuming another goal.
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { budgetMock, sonnerToast } = vi.hoisted(() => ({
  budgetMock: vi.fn(),
  sonnerToast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }),
}));

vi.mock('sonner', () => ({ toast: sonnerToast }));
vi.mock('@/store/chat/goals/useGoalStore', () => ({
  useGoalStore: { getState: () => ({ updateGoalBudget: budgetMock }) },
}));

import { GoalBudgetLimitedAction } from '../GoalBudgetLimitedAction';

const t = ((key: string) => key) as unknown as Parameters<typeof GoalBudgetLimitedAction>[0]['t'];

function setup() {
  const onAction = vi.fn().mockResolvedValue(true);
  render(<GoalBudgetLimitedAction chatId="chat-1" goalId="goal-1" onAction={onAction} t={t} />);
  return { onAction, button: screen.getByRole('button', { name: 'addTokensAndResume' }) };
}

describe('GoalBudgetLimitedAction', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('adds the tokens to the goal on screen and then resumes it', async () => {
    budgetMock.mockResolvedValue({ outcome: 'done' });
    const { onAction, button } = setup();

    fireEvent.click(button);

    await waitFor(() => expect(onAction).toHaveBeenCalledWith('resume'));
    expect(budgetMock).toHaveBeenCalledWith('chat-1', 'goal-1', 10_000);
    expect(sonnerToast.error).not.toHaveBeenCalled();
  });

  it('adds the tokens once however often the button is pressed while the request is out', async () => {
    let answer: (result: { outcome: 'done' }) => void = () => undefined;
    budgetMock.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    const { onAction, button } = setup();

    fireEvent.click(button);
    await waitFor(() => expect(button).toBeDisabled());
    fireEvent.click(button);
    expect(budgetMock).toHaveBeenCalledTimes(1);

    answer({ outcome: 'done' });
    await waitFor(() => expect(onAction).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(button).toBeEnabled());
  });

  it.each([
    ['stale', 'goalActionStale'],
    ['unconfirmed', 'goalActionUnconfirmed'],
    ['failed', 'budgetUpdateFailed'],
  ] as const)('a %s top-up is worded for what happened and resumes nothing', async (outcome, message) => {
    budgetMock.mockResolvedValue({ outcome });
    const { onAction, button } = setup();

    fireEvent.click(button);

    await waitFor(() => expect(sonnerToast.error).toHaveBeenCalledWith(message));
    expect(onAction).not.toHaveBeenCalled();
    await waitFor(() => expect(button).toBeEnabled());
  });

  it('resumes nothing and says nothing more when a risk rule holds the request', async () => {
    budgetMock.mockResolvedValue({ outcome: 'held' });
    const { onAction, button } = setup();

    fireEvent.click(button);

    await waitFor(() => expect(button).toBeEnabled());
    expect(onAction).not.toHaveBeenCalled();
    expect(sonnerToast.error).not.toHaveBeenCalled();
  });
});
