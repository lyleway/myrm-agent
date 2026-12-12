// @vitest-environment jsdom
/**
 * The card's subgoal removal and budget top-up are made for the goal on screen, as the server has it.
 *
 * Real scenario: another tab removed the first subgoal, so the card's second row is no longer at position 1. The
 * removal names the creation time the card shows and is refused as stale; the card then lists what the server has.
 * A goal that ran out of budget is topped up once and resumed, both for the goal the card shows.
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { fetchMock, chatState, sonnerToast, stableT } = vi.hoisted(() => ({
  stableT: (key: string) => key,
  fetchMock: vi.fn(),
  chatState: { chatId: 'chat-1' },
  sonnerToast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }),
}));

vi.mock('next-intl', () => ({ useTranslations: () => stableT }));
vi.mock('sonner', () => ({ toast: sonnerToast }));
vi.mock('@/lib/api', () => ({ fetchWithTimeout: fetchMock }));
vi.mock('@/components/features/checkpoint/TaskAirbagCapsule', () => ({ TaskAirbagCapsule: () => null }));
vi.mock('@/services/notification', () => ({
  notificationService: { permission: 'default', requestPermission: vi.fn() },
}));
vi.mock('@/store/useChatStore', () => ({
  default: Object.assign((selector: (state: typeof chatState) => unknown) => selector(chatState), {
    getState: () => chatState,
  }),
}));

import { useGoalStore } from '@/store/chat/goals/useGoalStore';
import { normalizeGoalState } from '@/store/chat/messageStream/streamHelpers';
import { GoalStatusCard } from '../GoalStatusCard';
import type { GoalStatus } from '../goalStatusTypes';

const json = (status: number, body: unknown = {}) => new Response(JSON.stringify(body), { status });
const refusal = (status: number, code: string) => json(status, { detail: { code, message: 'refused' } });

const FIRST = '2026-01-01T00:00:00+00:00';
const SECOND = '2026-01-01T00:00:05+00:00';

const goalPayload = (status: GoalStatus, subgoals: { text: string; created_at: string }[]) => ({
  goal_id: 'g1',
  objective: 'Ship it',
  status,
  tokens_used: 0,
  time_used_seconds: 0,
  subgoals,
});

const requestsTo = (urlEnd: string, method?: string) =>
  fetchMock.mock.calls.filter(
    ([url, init]) => String(url).endsWith(urlEnd) && (init as RequestInit | undefined)?.method === method,
  );

async function openCard(goal: ReturnType<typeof goalPayload>): Promise<void> {
  useGoalStore.setState({ chatId: chatState.chatId, activeGoal: normalizeGoalState(goal) });
  render(<GoalStatusCard />);
  fireEvent.click(await screen.findByTestId('goal-status-header'));
}

/**
 * The server holds `before` until the DELETE arrives and `after` from then on; the DELETE is answered with `reply`.
 * The card reads the goal when it opens, so what the server holds must be what the card was opened with.
 */
function serveSubgoalRemoval(
  before: ReturnType<typeof goalPayload>,
  after: ReturnType<typeof goalPayload>,
  reply: () => Response,
): void {
  let held = before;
  fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
    if (init?.method === 'DELETE') {
      held = after;
      return reply();
    }
    return String(url).endsWith('/status') ? json(200, { goal: held }) : json(200);
  });
}

const TWO_SUBGOALS = goalPayload('active', [
  { text: 'first', created_at: FIRST },
  { text: 'second', created_at: SECOND },
]);

describe('GoalStatusCard subgoal removal', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    chatState.chatId = 'chat-1';
  });

  it('removes the subgoal at the position the card shows, naming its creation time, and lists the goal again', async () => {
    serveSubgoalRemoval(TWO_SUBGOALS, goalPayload('active', [{ text: 'first', created_at: FIRST }]), () => json(200));
    await openCard(TWO_SUBGOALS);

    fireEvent.click(screen.getAllByRole('button', { name: 'removeSubgoal' })[1] as HTMLElement);

    await waitFor(() => expect(sonnerToast.success).toHaveBeenCalledWith('subgoalRemoved'));
    const removals = fetchMock.mock.calls.filter(([, init]) => (init as RequestInit | undefined)?.method === 'DELETE');
    expect(removals.map(([url]) => url)).toEqual([
      '/goals/chat-1/subgoals/1?goal_id=g1&created_at=2026-01-01T00%3A00%3A05%2B00%3A00',
    ]);
    await waitFor(() => expect(screen.queryByText('second')).toBeNull());
    expect(screen.getByText('first')).toBeInTheDocument();
  });

  it('is refused as stale, removing nothing, when the list changed elsewhere, and shows the list the server has', async () => {
    // The server's list lost its first subgoal elsewhere, which the card learns of only when its removal is refused.
    serveSubgoalRemoval(TWO_SUBGOALS, goalPayload('active', [{ text: 'second', created_at: SECOND }]), () =>
      refusal(409, 'goal_state_conflict'),
    );
    await openCard(TWO_SUBGOALS);

    fireEvent.click(screen.getAllByRole('button', { name: 'removeSubgoal' })[1] as HTMLElement);

    await waitFor(() => expect(sonnerToast.error).toHaveBeenCalledWith('goalActionStale'));
    await waitFor(() => expect(screen.queryByText('first')).toBeNull());
    expect(screen.getByText('second')).toBeInTheDocument();
    expect(sonnerToast.success).not.toHaveBeenCalled();
  });
});

describe('GoalStatusCard budget top-up', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    chatState.chatId = 'chat-1';
  });

  it('adds the tokens for the goal on screen, then resumes that goal', async () => {
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
      if (init?.method !== 'POST') {
        return json(200);
      }
      return String(url).endsWith('/budget')
        ? json(200, { status: 'success', new_budget: { max_tokens: 60_000 } })
        : json(200, { status: 'success', goal_id: 'g1', new_status: 'active' });
    });
    await openCard(goalPayload('budget_limited', []));

    fireEvent.click(screen.getByRole('button', { name: 'addTokensAndResume' }));

    await waitFor(() => expect(useGoalStore.getState().activeGoal?.status).toBe('active'));
    const budget = requestsTo('/goals/chat-1/budget', 'POST');
    expect(budget.map(([, init]) => JSON.parse(String((init as RequestInit).body)))).toEqual([
      { goal_id: 'g1', additional_tokens: 10_000 },
    ]);
    const status = requestsTo('/goals/chat-1/status', 'POST');
    expect(status.map(([, init]) => JSON.parse(String((init as RequestInit).body)))).toEqual([
      { action: 'resume', goal_id: 'g1' },
    ]);
    expect(useGoalStore.getState().activeGoal?.budget?.maxTokens).toBe(60_000);
  });

  it('adds no tokens and resumes nothing when the goal on screen has moved on', async () => {
    fetchMock.mockImplementation(async (_url: string, init?: RequestInit) =>
      init?.method === 'POST' ? refusal(409, 'goal_state_conflict') : json(200),
    );
    await openCard(goalPayload('budget_limited', []));

    fireEvent.click(screen.getByRole('button', { name: 'addTokensAndResume' }));

    await waitFor(() => expect(sonnerToast.error).toHaveBeenCalledWith('goalActionStale'));
    expect(requestsTo('/goals/chat-1/status', 'POST')).toHaveLength(0);
    expect(useGoalStore.getState().activeGoal?.status).toBe('budget_limited');
  });
});
