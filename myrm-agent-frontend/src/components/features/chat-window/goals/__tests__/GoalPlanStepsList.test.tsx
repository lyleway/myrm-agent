import { beforeEach, describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import useChatStore from '@/store/useChatStore';
import useWorkspaceStore from '@/store/useWorkspaceStore';
import { GoalPlanStepsList } from '../GoalPlanStepsList';

const CHAT_ID = 'chat-1';

describe('GoalPlanStepsList', () => {
  beforeEach(() => {
    useChatStore.setState({ chatId: CHAT_ID, loading: false, abortController: null, sessionStatuses: {} });
    useWorkspaceStore.setState({ panes: [], activePaneId: null });
  });

  it('renders goal title and step descriptions', () => {
    render(
      <GoalPlanStepsList
        goal="Ship planning UX"
        steps={[
          { step_id: 'a', description: 'Enable planning', status: 'completed', expected_output: '', dependencies: [] },
          { step_id: 'b', description: 'Verify todos', status: 'in_progress', expected_output: '', dependencies: [] },
        ]}
        compact
      />,
    );

    expect(screen.getByText('Ship planning UX')).toBeTruthy();
    expect(screen.getByText(/Enable planning/)).toBeTruthy();
    expect(screen.getByText(/Verify todos/)).toBeTruthy();
  });

  it('marks each step row with its status for the browser E2E', () => {
    render(
      <GoalPlanStepsList
        goal="Ship planning UX"
        steps={[
          { step_id: 'a', description: 'Enable planning', status: 'completed', expected_output: '', dependencies: [] },
          { step_id: 'b', description: 'Verify todos', status: 'in_progress', expected_output: '', dependencies: [] },
        ]}
      />,
    );

    const rows = screen.getAllByTestId('goal-plan-step');
    expect(rows.map((row) => row.getAttribute('data-status'))).toEqual(['completed', 'in_progress']);
    expect(rows.map((row) => row.textContent)).toEqual(['1. Enable planning', '2. Verify todos']);
  });

  describe('in-progress step icon', () => {
    function renderUnfinishedPlan() {
      render(
        <GoalPlanStepsList
          goal="Ship planning UX"
          steps={[
            {
              step_id: 'a',
              description: 'Enable planning',
              status: 'in_progress',
              expected_output: '',
              dependencies: [],
            },
            { step_id: 'b', description: 'Verify todos', status: 'pending', expected_output: '', dependencies: [] },
          ]}
        />,
      );
      return screen.getAllByTestId('goal-plan-step');
    }

    it('spins the in-progress step while this client holds the controller of a turn', () => {
      useChatStore.setState({ loading: true, abortController: new AbortController() });

      const [inProgress, pending] = renderUnfinishedPlan();

      expect(inProgress.querySelector('svg.animate-spin')).not.toBeNull();
      expect(pending.querySelector('svg.animate-spin')).toBeNull();
    });

    it('spins the in-progress step for a turn the server runs without a controller in this client', () => {
      useChatStore.setState({ sessionStatuses: { [CHAT_ID]: 'generating' } });

      const [inProgress] = renderUnfinishedPlan();

      expect(inProgress.querySelector('svg.animate-spin')).not.toBeNull();
    });

    it('keeps the in-progress step still while the page only loads the history of the chat', () => {
      useChatStore.setState({ loading: true });

      const [inProgress] = renderUnfinishedPlan();

      expect(inProgress.querySelector('svg.animate-spin')).toBeNull();
    });

    it('keeps the in-progress step still, yet apart from a pending one, when no turn is running', () => {
      const [inProgress, pending] = renderUnfinishedPlan();

      const inProgressIcon = inProgress.querySelector('svg');
      expect(inProgressIcon).not.toBeNull();
      expect(inProgressIcon?.classList.contains('animate-spin')).toBe(false);
      expect(inProgressIcon?.getAttribute('class')).not.toBe(pending.querySelector('svg')?.getAttribute('class'));
    });
  });
});
