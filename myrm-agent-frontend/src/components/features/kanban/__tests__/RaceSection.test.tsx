import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import RaceSection from '../RaceSection';
import type { KanbanTask } from '@/services/kanban';
import * as kanbanService from '@/services/kanban';

const runnable = vi.hoisted(() => ({ value: { allowed: true, agents: [] as string[] } }));

vi.mock('../useRunnableExternalAgents', async () => ({
  ...(await vi.importActual<typeof import('../useRunnableExternalAgents')>('../useRunnableExternalAgents')),
  useRunnableExternalAgents: () => runnable.value,
}));

vi.mock('@/services/kanban', () => ({
  raceLanes: vi.fn(),
  raceEstimate: vi.fn(),
  raceStart: vi.fn(),
  raceDecide: vi.fn(),
  raceLaneChanges: vi.fn(),
  raceLaneFile: vi.fn(),
}));

vi.mock('next-intl', () => {
  const stableT = (key: string) => key;
  return {
    useLocale: () => 'en',
    useTranslations: () => stableT,
  };
});

vi.mock('@/components/features/artifacts/renderers/DiffPreview', () => ({
  default: () => <div data-testid="lane-diff-view" />,
}));

vi.mock('@/store/useAgentStore', () => ({
  default: (selector: (state: { agents: never[]; fetchAgents: () => void }) => unknown) =>
    selector({ agents: [], fetchAgents: vi.fn() }),
}));

const stableT = (key: string) => key;

function makeTask(overrides: Partial<KanbanTask> = {}): KanbanTask {
  return {
    task_id: 'parent-1',
    board_id: 'board-1',
    title: 'Fix retry',
    description: 'Make it idempotent',
    status: 'backlog',
    priority: 'normal',
    branch: 'feature/retry',
    retry_count: 0,
    max_retries: 3,
    consecutive_failures: 0,
    result: '',
    error: '',
    metadata: {},
    extra_skill_ids: [],
    attachment_ids: [],
    attachments: [],
    dep_count: 0,
    ...overrides,
  } as KanbanTask;
}

describe('RaceSection', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    runnable.value = { allowed: true, agents: [] };
  });

  it('shows the start form when no lanes exist and the task has a branch', async () => {
    vi.mocked(kanbanService.raceLanes).mockResolvedValue({ parent_task_id: 'parent-1', lanes: [] });
    vi.mocked(kanbanService.raceEstimate).mockResolvedValue({
      lanes: 3,
      per_lane_avg_tokens: 1000,
      total_tokens: 3000,
      based_on_completed_tasks: 2,
    });
    const onChanged = vi.fn();
    render(<RaceSection boardId="board-1" task={makeTask()} onChanged={onChanged} t={stableT} />);

    await waitFor(() => expect(screen.getByTestId('race-section')).toBeInTheDocument());
    expect(screen.getByText('raceStart')).toBeDisabled();

    fireEvent.click(screen.getByText('raceConfirmCost'));
    fireEvent.click(screen.getByText('raceStart'));

    await waitFor(() =>
      expect(kanbanService.raceStart).toHaveBeenCalledWith('board-1', 'parent-1', {
        lanes: [
          { instruction_variant: undefined },
          { instruction_variant: undefined },
          { instruction_variant: undefined },
        ],
        confirm_cost: true,
      }),
    );
    expect(onChanged).toHaveBeenCalled();
  });

  it('maps backend error codes to friendly copy', async () => {
    vi.mocked(kanbanService.raceLanes).mockResolvedValue({ parent_task_id: 'parent-1', lanes: [] });
    vi.mocked(kanbanService.raceEstimate).mockResolvedValue({
      lanes: 3,
      per_lane_avg_tokens: 1000,
      total_tokens: 3000,
      based_on_completed_tasks: 0,
    });
    vi.mocked(kanbanService.raceStart).mockRejectedValue({ businessCode: 'insufficient_slots' });
    render(<RaceSection boardId="board-1" task={makeTask()} onChanged={vi.fn()} t={stableT} />);
    await waitFor(() => expect(screen.getByText('raceStart')).toBeInTheDocument());
    fireEvent.click(screen.getByText('raceConfirmCost'));
    fireEvent.click(screen.getByText('raceStart'));
    await waitFor(() => expect(screen.getByText('raceErrorSlots')).toBeInTheDocument());
  });

  it('expands lane changes and shows the side-by-side diff', async () => {
    vi.mocked(kanbanService.raceLanes).mockResolvedValue({
      parent_task_id: 'parent-1',
      lanes: [
        {
          task_id: 'lane-a',
          title: 'Fix retry（方案A）',
          status: 'in_review',
          agent_id: null,
          branch: 'feature/retry',
          result: '',
          total_tokens: 0,
        },
      ],
    });
    vi.mocked(kanbanService.raceLaneChanges).mockResolvedValue({
      lane_task_id: 'lane-a',
      target_branch: 'feature/retry',
      lane_branch: 'feature/retry-lane-a',
      truncated: false,
      files: [{ path: 'src/a.py', additions: 10, deletions: 2 }],
    });
    vi.mocked(kanbanService.raceLaneFile).mockResolvedValue({
      lane_task_id: 'lane-a',
      path: 'src/a.py',
      target_content: 'old',
      lane_content: 'new',
      truncated: false,
    });
    render(<RaceSection boardId="board-1" task={makeTask()} onChanged={vi.fn()} t={stableT} />);
    await waitFor(() => expect(screen.getByText('Fix retry（方案A）')).toBeInTheDocument());
    fireEvent.click(screen.getByText('raceChanges'));
    await waitFor(() => expect(screen.getByText('src/a.py')).toBeInTheDocument());
    fireEvent.click(screen.getByText('src/a.py'));
    await waitFor(() => expect(screen.getByTestId('lane-diff-view')).toBeInTheDocument());
    expect(kanbanService.raceLaneFile).toHaveBeenCalledWith('board-1', 'parent-1', 'lane-a', 'src/a.py');
  });

  it('shows a branch hint when the task has no branch', async () => {
    vi.mocked(kanbanService.raceLanes).mockResolvedValue({ parent_task_id: 'parent-1', lanes: [] });
    render(<RaceSection boardId="board-1" task={makeTask({ branch: null })} onChanged={vi.fn()} t={stableT} />);
    await waitFor(() => expect(screen.getByText('raceNeedsBranch')).toBeInTheDocument());
  });

  it('explains that a race stays in one repository instead of offering one for a task that spans several', async () => {
    vi.mocked(kanbanService.raceLanes).mockResolvedValue({ parent_task_id: 'parent-1', lanes: [] });
    render(
      <RaceSection boardId="board-1" task={makeTask({ extra_repos: ['/work/web'] })} onChanged={vi.fn()} t={stableT} />,
    );

    await waitFor(() => expect(screen.getByText('raceSingleRepo')).toBeInTheDocument());
    expect(screen.queryByText('raceNeedsBranch')).toBeNull();
    expect(screen.queryByText('raceStart')).toBeNull();
  });

  it('offers a race to a task whose list of further repositories is empty', async () => {
    vi.mocked(kanbanService.raceLanes).mockResolvedValue({ parent_task_id: 'parent-1', lanes: [] });
    vi.mocked(kanbanService.raceEstimate).mockResolvedValue({
      lanes: 3,
      per_lane_avg_tokens: 1000,
      total_tokens: 3000,
      based_on_completed_tasks: 0,
    });
    render(<RaceSection boardId="board-1" task={makeTask({ extra_repos: [] })} onChanged={vi.fn()} t={stableT} />);

    await waitFor(() => expect(screen.getByText('raceStart')).toBeInTheDocument());
    expect(screen.queryByText('raceSingleRepo')).toBeNull();
  });

  it('words a refusal to race a task that spans several repositories', async () => {
    vi.mocked(kanbanService.raceLanes).mockResolvedValue({ parent_task_id: 'parent-1', lanes: [] });
    vi.mocked(kanbanService.raceEstimate).mockResolvedValue({
      lanes: 3,
      per_lane_avg_tokens: 1000,
      total_tokens: 3000,
      based_on_completed_tasks: 0,
    });
    vi.mocked(kanbanService.raceStart).mockRejectedValue({ businessCode: 'race_single_repository' });
    render(<RaceSection boardId="board-1" task={makeTask()} onChanged={vi.fn()} t={stableT} />);
    await waitFor(() => expect(screen.getByText('raceStart')).toBeInTheDocument());
    fireEvent.click(screen.getByText('raceConfirmCost'));
    fireEvent.click(screen.getByText('raceStart'));
    await waitFor(() => expect(screen.getByText('raceSingleRepo')).toBeInTheDocument());
  });

  it('lists lanes and decides the winner', async () => {
    vi.mocked(kanbanService.raceLanes).mockResolvedValue({
      parent_task_id: 'parent-1',
      lanes: [
        {
          task_id: 'lane-a',
          title: 'Fix retry（方案A）',
          status: 'in_review',
          agent_id: null,
          branch: 'feature/retry',
          result: 'done A',
          total_tokens: 1200,
        },
        {
          task_id: 'lane-b',
          title: 'Fix retry（方案B）',
          status: 'running',
          agent_id: null,
          branch: 'feature/retry',
          result: '',
          total_tokens: 0,
        },
      ],
    });
    vi.mocked(kanbanService.raceDecide).mockResolvedValue({
      parent_task_id: 'parent-1',
      winner_task_id: 'lane-a',
      archived_lane_ids: ['lane-b'],
    });
    const onChanged = vi.fn();
    render(<RaceSection boardId="board-1" task={makeTask()} onChanged={onChanged} t={stableT} />);

    await waitFor(() => expect(screen.getByText('Fix retry（方案A）')).toBeInTheDocument());
    fireEvent.click(screen.getByText('racePickWinner'));
    await waitFor(() =>
      expect(kanbanService.raceDecide).toHaveBeenCalledWith('board-1', 'parent-1', {
        winner_task_id: 'lane-a',
      }),
    );
    expect(onChanged).toHaveBeenCalled();
  });

  describe('lane executors', () => {
    const emptyRace = () => {
      vi.mocked(kanbanService.raceLanes).mockResolvedValue({ parent_task_id: 'parent-1', lanes: [] });
      vi.mocked(kanbanService.raceEstimate).mockResolvedValue({
        lanes: 3,
        per_lane_avg_tokens: 1000,
        total_tokens: 3000,
        based_on_completed_tasks: 2,
      });
    };

    it('offers no executor choice while there is no external agent to choose', async () => {
      emptyRace();
      render(<RaceSection boardId="board-1" task={makeTask()} onChanged={vi.fn()} t={stableT} />);

      await waitFor(() => expect(screen.getByText('raceStart')).toBeInTheDocument());
      expect(screen.queryByTestId('race-lane-executor-0')).toBeNull();
    });

    it('runs each lane on the external agent chosen for it, and leaves the others on the task', async () => {
      emptyRace();
      runnable.value = { allowed: true, agents: ['claude', 'codex'] };
      render(<RaceSection boardId="board-1" task={makeTask()} onChanged={vi.fn()} t={stableT} />);
      await waitFor(() => expect(screen.getByTestId('race-lane-executor-0')).toBeInTheDocument());

      const first = screen.getByTestId('race-lane-executor-0') as HTMLSelectElement;
      expect([...first.options].map((option) => option.value)).toEqual(['', 'claude', 'codex']);
      expect(first.options[0].textContent).toBe('raceLaneExecutorInherit');
      await userEvent.selectOptions(first, 'claude');
      await userEvent.selectOptions(screen.getByTestId('race-lane-executor-2'), 'codex');
      fireEvent.click(screen.getByText('raceConfirmCost'));
      fireEvent.click(screen.getByText('raceStart'));

      await waitFor(() => expect(kanbanService.raceStart).toHaveBeenCalledTimes(1));
      const { lanes } = vi.mocked(kanbanService.raceStart).mock.calls[0][2];
      expect(lanes.map((lane) => lane.external_agent)).toEqual(['claude', undefined, 'codex']);
    });

    it('names the external agent a lane ran on', async () => {
      vi.mocked(kanbanService.raceLanes).mockResolvedValue({
        parent_task_id: 'parent-1',
        lanes: [
          {
            task_id: 'lane-a',
            title: 'Fix retry（方案A）',
            status: 'in_review',
            agent_id: null,
            external_agent: 'claude',
            branch: 'feature/retry',
            result: '',
            total_tokens: 0,
          },
        ],
      });
      render(<RaceSection boardId="board-1" task={makeTask()} onChanged={vi.fn()} t={stableT} />);

      await waitFor(() => expect(screen.getByText('claude')).toBeInTheDocument());
    });
  });
});
