/** @vitest-environment jsdom */
'use client';

import { render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { Plan } from '@/store/chat/goals/usePlanStore';

const basePlan: Plan = {
  goal: 'Add user auth',
  reasoning: '',
  steps: [
    {
      step_id: 'step_1',
      description: 'Explore current code',
      expected_output: '',
      status: 'pending',
      dependencies: [],
    },
  ],
};

let mockPlanState = {
  plan: basePlan as Plan | null,
  fetchPlan: vi.fn(),
  clearPlan: vi.fn(),
};

let mockGoalState = {
  activeGoal: null as { status: string } | null,
  queuedGoals: [] as Array<{ goal_id: string; objective: string }>,
  fetchQueue: vi.fn(),
  cancelQueuedGoal: vi.fn(),
  reorderQueue: vi.fn(),
};

// The plan list reads the same signals as the Stop control: the controller of a turn and the server-reported status.
const mockChatState = { chatId: 'test-chat-id', abortController: null, sessionStatuses: {} };

vi.mock('@/store/useChatStore', () => ({
  default: vi.fn((selector: (state: typeof mockChatState) => unknown) => selector(mockChatState)),
}));

vi.mock('@/store/chat/goals/usePlanStore', () => ({
  usePlanStore: Object.assign(
    vi.fn((selector?: (state: typeof mockPlanState) => unknown) => {
      if (selector) {
        return selector(mockPlanState);
      }
      return mockPlanState;
    }),
    { getState: () => mockPlanState },
  ),
}));

vi.mock('@/store/chat/goals/useGoalStore', () => ({
  useGoalStore: Object.assign(
    vi.fn((selector?: (state: typeof mockGoalState) => unknown) => {
      if (selector) {
        return selector(mockGoalState);
      }
      return mockGoalState;
    }),
    { getState: () => mockGoalState },
  ),
}));

const stableT = (key: string) => key;

vi.mock('next-intl', () => ({
  useTranslations: () => stableT,
}));

vi.mock('@/components/primitives/scroll-area', () => ({
  ScrollArea: ({ children }: { children: React.ReactNode }) => <div data-testid="scroll-area">{children}</div>,
}));

describe('GoalControlPlane', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockPlanState = {
      plan: { ...basePlan },
      fetchPlan: vi.fn(),
      clearPlan: vi.fn(),
    };
    mockGoalState = {
      activeGoal: null,
      queuedGoals: [],
      fetchQueue: vi.fn(),
      cancelQueuedGoal: vi.fn(),
      reorderQueue: vi.fn(),
    };
  });

  it('renders todo steps from plan', async () => {
    const { GoalControlPlane } = await import('../goals/GoalControlPlane');
    render(<GoalControlPlane />);

    expect(screen.getByText('1. Explore current code')).toBeDefined();
    expect(screen.getByText('goalPlan')).toBeDefined();
  });

  it('renders null when there is no plan', async () => {
    mockPlanState.plan = null;

    const { GoalControlPlane } = await import('../goals/GoalControlPlane');
    const { container } = render(<GoalControlPlane />);

    expect(container.innerHTML).toBe('');
  });
});
