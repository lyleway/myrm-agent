// @vitest-environment jsdom
'use client';

import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { describe, expect, it, vi, beforeEach } from 'vitest';
import React from 'react';

const mockPush = vi.fn();
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: mockPush, replace: vi.fn(), prefetch: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => '/',
}));

const translations: Record<string, string> = {
  title: 'Background Tasks',
  empty: 'No active tasks or goals',
  searchPlaceholder: 'Filter tasks or goals...',
  clearSearch: 'Clear search',
  noSearchResults: 'No matching tasks or goals found',
  ephemeralRegistryNotice: 'Long-running tasks are in-memory only',
  durableRegistryNotice: 'Long-running task history is saved',
  shellSection: 'Long-running tasks',
  agentSection: 'Agent tasks',
  goalsSection: 'Goals',
  'media.section': 'Media Generation',
  'media.recentSection': 'Recent Terminal Media',
  'media.showRecent': 'Show recent',
  'media.hideRecent': 'Hide recent',
};

const stableT = (namespace?: string) => (key: string) => {
  const fullKey = namespace ? `${namespace}.${key}` : key;
  return translations[fullKey] || translations[key] || key;
};

vi.mock('next-intl', () => ({
  useTranslations: (namespace?: string) => stableT(namespace),
  useLocale: () => 'en',
}));

vi.mock('@/components/primitives/popover', () => ({
  Popover: ({ children, open }: { children: React.ReactNode; open?: boolean }) => (
    <div data-testid="popover" data-open={open}>
      {children}
    </div>
  ),
  PopoverTrigger: ({ children }: { children: React.ReactNode }) => <div data-testid="popover-trigger">{children}</div>,
  PopoverContent: ({ children }: { children: React.ReactNode }) => <div data-testid="popover-content">{children}</div>,
}));

vi.mock('@/components/primitives/tooltip', () => ({
  Tooltip: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  TooltipTrigger: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  TooltipContent: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
}));

vi.mock('@/components/primitives/button', () => ({
  Button: ({ children, onClick, ...props }: React.ButtonHTMLAttributes<HTMLButtonElement>) => (
    <button onClick={onClick} {...props}>
      {children}
    </button>
  ),
}));

const toastMock = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock('@/lib/utils/toast', () => ({ toast: toastMock }));

const mockListBackgroundTasks = vi.fn();
const mockCancelBackgroundTask = vi.fn();
const mockSteerBackgroundTask = vi.fn();
const mockSendShellBackgroundStdin = vi.fn();

vi.mock('@/services/background-tasks', () => ({
  listBackgroundTasks: () => mockListBackgroundTasks(),
  cancelBackgroundTask: (id: string) => mockCancelBackgroundTask(id),
  steerBackgroundTask: (id: string, text: string) => mockSteerBackgroundTask(id, text),
  sendShellBackgroundStdin: (id: string, text: string, opts?: unknown) => mockSendShellBackgroundStdin(id, text, opts),
  evictedFilenameFromVaultRef: (ref: string) => ref,
}));

vi.mock('@/services/backgroundTasksRefresh', () => ({
  subscribeBackgroundTasksChanged: vi.fn(() => () => {}),
}));

vi.mock('@/services/mediaTasks', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/services/mediaTasks')>();
  return {
    ...actual,
    cancelMediaTask: vi.fn(),
  };
});

const mockMediaTasks = [
  {
    task_id: 'media-1',
    task_type: 'image_generate',
    status: 'running',
    progress: 50,
    created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(),
    payload: { prompt: 'A futuristic city skyline', chat_id: 'chat-m1' },
  },
];
const mockRecentTerminalMediaTasks: unknown[] = [];
const mockRefetchMediaTasks = vi.fn();

vi.mock('@/hooks/tasks/useMediaBackgroundTasks', () => ({
  useMediaBackgroundTasks: () => ({
    mediaTasks: mockMediaTasks,
    recentTerminalMediaTasks: mockRecentTerminalMediaTasks,
    refetchMediaTasks: mockRefetchMediaTasks,
  }),
}));

vi.mock('@/hooks/tasks/useGlobalMediaTaskNotifications', () => ({
  useGlobalMediaTaskNotifications: vi.fn(),
}));

const goalReceipt = (newStatus: string) =>
  new Response(JSON.stringify({ status: 'success', goal_id: 'goal-1', new_status: newStatus }), { status: 200 });
const goalRefusal = (status: number, code: string) =>
  new Response(JSON.stringify({ detail: { code, message: 'refused' } }), { status });

/** What the server answers a goal control; a function that throws stands for an answer that never came. */
let goalActionReply: () => Response = () => goalReceipt('paused');
let goalStatus = 'active';
/** While set, the server has not answered the goal control yet. */
let goalActionGate: Promise<void> | null = null;

vi.mock('@/lib/api', () => ({
  fetchWithTimeout: vi.fn(async (url: string) => {
    if (url === '/goals/chat-g1/status') {
      await goalActionGate;
      return goalActionReply();
    }
    if (url === '/goals/active') {
      return {
        ok: true,
        json: async () => ({
          goals: [
            {
              goal_id: 'goal-1',
              objective: 'Refactor database models',
              status: goalStatus,
              session_id: 'chat-g1',
              created_at: new Date().toISOString(),
              tokens_used: 1200,
            },
          ],
        }),
      };
    }
    return { ok: true, json: async () => ({}) };
  }),
}));

import { fetchWithTimeout } from '@/lib/api';
import BackgroundTasksPanel from '../BackgroundTasksPanel';

describe('BackgroundTasksPanel with Search and Filter', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockCancelBackgroundTask.mockResolvedValue({
      message: 'cancelled',
      task_id: 'shell-left-1',
      leftover_processes: 0,
    });
    goalActionReply = () => goalReceipt('paused');
    goalStatus = 'active';
    goalActionGate = null;
    mockListBackgroundTasks.mockResolvedValue({
      tasks: [
        {
          task_id: 'shell-task-101',
          kind: 'shell',
          command: 'npm run build',
          prompt: 'Execute project frontend build',
          status: 'running',
          result_preview: 'Compiling typescript files...',
          job_id: 'job-shell-1',
          created_at: Math.floor(Date.now() / 1000) - 60,
        },
        {
          task_id: 'agent-task-202',
          kind: 'agent',
          prompt: 'Analyze competitor product pricing',
          status: 'running',
          result_preview: 'Extracting pricing table data',
          created_at: Math.floor(Date.now() / 1000) - 120,
        },
      ],
      registry_ephemeral: false,
    });
  });

  it('renders search input when tasks or goals exist', async () => {
    render(<BackgroundTasksPanel trigger={<button data-testid="panel-trigger">Open</button>} />);

    // Open popover by clicking trigger
    const trigger = screen.getByTestId('panel-trigger');
    fireEvent.click(trigger);

    const searchInput = await screen.findByTestId('background-tasks-search-input');
    expect(searchInput).toBeDefined();
    expect(searchInput.getAttribute('placeholder')).toBe('Filter tasks or goals...');
  });

  it('filters task rows dynamically as user types query', async () => {
    render(<BackgroundTasksPanel trigger={<button data-testid="panel-trigger">Open</button>} />);

    const trigger = screen.getByTestId('panel-trigger');
    fireEvent.click(trigger);

    // Wait for content to load
    expect(await screen.findByText('Execute project frontend build')).toBeDefined();
    expect(screen.getByText('Analyze competitor product pricing')).toBeDefined();
    expect(screen.getByText('Refactor database models')).toBeDefined();

    const searchInput = screen.getByTestId('background-tasks-search-input');

    // Type query matching only the shell task
    fireEvent.change(searchInput, { target: { value: 'frontend build' } });

    await waitFor(() => {
      expect(screen.getByText('Execute project frontend build')).toBeDefined();
      expect(screen.queryByText('Analyze competitor product pricing')).toBeNull();
      expect(screen.queryByText('Refactor database models')).toBeNull();
    });

    // Clear search using the clear button
    const clearButton = screen.getByRole('button', { name: 'Clear search' });
    fireEvent.click(clearButton);

    await waitFor(() => {
      expect(screen.getByText('Execute project frontend build')).toBeDefined();
      expect(screen.getByText('Analyze competitor product pricing')).toBeDefined();
      expect(screen.getByText('Refactor database models')).toBeDefined();
    });
  });

  it('shows no-results state when search query matches nothing', async () => {
    render(<BackgroundTasksPanel trigger={<button data-testid="panel-trigger">Open</button>} />);

    const trigger = screen.getByTestId('panel-trigger');
    fireEvent.click(trigger);

    await screen.findByText('Execute project frontend build');

    const searchInput = screen.getByTestId('background-tasks-search-input');
    fireEvent.change(searchInput, { target: { value: 'nonexistent-query-xyz' } });

    await waitFor(() => {
      expect(screen.getByText('No matching tasks or goals found')).toBeDefined();
      expect(screen.queryByText('Execute project frontend build')).toBeNull();
    });
  });

  it('submits a structured terminal option with one touch', async () => {
    mockListBackgroundTasks.mockResolvedValue({
      tasks: [
        {
          task_id: 'shell-prompt-1',
          kind: 'shell',
          prompt: 'npm create vite',
          status: 'running',
          created_at: Math.floor(Date.now() / 1000) - 10,
          job_id: 'job-prompt-1',
          waiting_for_input: true,
          stdin_closed: false,
          interactive_prompt: {
            kind: 'confirm',
            question: 'Proceed?',
            default_value: 'y',
            options: [
              { id: 'confirm-1', label: 'y', value: 'y', submit: true },
              { id: 'confirm-2', label: 'n', value: 'n', submit: true },
            ],
          },
        },
      ],
      registry_ephemeral: false,
    });

    render(<BackgroundTasksPanel trigger={<button data-testid="panel-trigger">Open</button>} />);

    const trigger = screen.getByTestId('panel-trigger');
    fireEvent.click(trigger);

    expect(await screen.findByText('Proceed?')).toBeDefined();
    fireEvent.click(screen.getByTestId('background-task-prompt-option-confirm-1'));

    await waitFor(() => {
      expect(mockSendShellBackgroundStdin).toHaveBeenCalledWith('shell-prompt-1', 'y', { submit: true });
    });
  });

  describe('a finished shell task that left a program running', () => {
    const finishedShellTask = (leftoverProcesses: number, status = 'completed') => ({
      tasks: [
        {
          task_id: 'shell-left-1',
          kind: 'shell',
          prompt: 'start the dev server',
          status,
          created_at: Math.floor(Date.now() / 1000) - 30,
          job_id: 'job-left-1',
          exit_code: 0,
          leftover_processes: leftoverProcesses,
        },
      ],
      registry_ephemeral: false,
    });

    it.each(['completed', 'failed', 'cancelled'])(
      'says so and offers the same stop a running task has once it is %s',
      async (status) => {
        mockListBackgroundTasks.mockResolvedValue(finishedShellTask(1, status));
        render(<BackgroundTasksPanel trigger={<button data-testid="panel-trigger">Open</button>} />);
        fireEvent.click(screen.getByTestId('panel-trigger'));

        expect(await screen.findByTestId('background-task-leftover-hint')).toBeDefined();
        fireEvent.click(screen.getByTestId('background-task-leftover-stop'));

        await waitFor(() => {
          expect(mockCancelBackgroundTask).toHaveBeenCalledWith('shell-left-1');
        });
      },
    );

    async function pressStopOnTaskThatLeftAProgram() {
      mockListBackgroundTasks.mockResolvedValue(finishedShellTask(1));
      render(<BackgroundTasksPanel trigger={<button data-testid="panel-trigger">Open</button>} />);
      fireEvent.click(screen.getByTestId('panel-trigger'));
      fireEvent.click(await screen.findByTestId('background-task-leftover-stop'));
    }

    it('confirms what was stopped, not that a task was cancelled', async () => {
      await pressStopOnTaskThatLeftAProgram();

      await waitFor(() => expect(toastMock.success).toHaveBeenCalledWith('leftoverStopSuccess'));
      expect(toastMock.success).not.toHaveBeenCalledWith('cancelSuccess');
    });

    it('says the program could not be stopped, not that a task could not be cancelled', async () => {
      mockCancelBackgroundTask.mockRejectedValueOnce(new Error('network down'));

      await pressStopOnTaskThatLeftAProgram();

      await waitFor(() => expect(toastMock.error).toHaveBeenCalledWith('leftoverStopFailed'));
      expect(toastMock.error).not.toHaveBeenCalledWith('cancelFailed');
    });

    it('shows nothing extra once nothing is left running', async () => {
      mockListBackgroundTasks.mockResolvedValue(finishedShellTask(0));
      render(<BackgroundTasksPanel trigger={<button data-testid="panel-trigger">Open</button>} />);
      fireEvent.click(screen.getByTestId('panel-trigger'));

      await screen.findByText('start the dev server');
      expect(screen.queryByTestId('background-task-leftover-hint')).toBeNull();
      expect(screen.queryByTestId('background-task-leftover-stop')).toBeNull();
    });
  });

  describe('steering an agent task', () => {
    async function submitSteer(instruction: string) {
      render(<BackgroundTasksPanel trigger={<button data-testid="panel-trigger">Open</button>} />);
      fireEvent.click(screen.getByTestId('panel-trigger'));
      await screen.findByText('Analyze competitor product pricing');
      fireEvent.click(screen.getByRole('button', { name: 'steer' }));
      const input = screen.getByPlaceholderText('steerPlaceholder');
      fireEvent.change(input, { target: { value: instruction } });
      fireEvent.keyDown(input, { key: 'Enter' });
    }

    it('says so when the steer fails for an ordinary reason', async () => {
      mockSteerBackgroundTask.mockRejectedValue(new Error('network down'));

      await submitSteer('focus on EU prices');

      await waitFor(() => expect(toastMock.error).toHaveBeenCalledWith('steerFailed'));
    });

    it('adds no failure toast when the instruction was held, since the risk notice already explained it', async () => {
      mockSteerBackgroundTask.mockRejectedValue(
        Object.assign(new Error('Text held by a risk rule'), { data: { code: 'risk_held', rules: [] } }),
      );

      await submitSteer('use key sk-AAAAAABBBBBBCCCCCCDDDD-0');

      await waitFor(() => expect(mockSteerBackgroundTask).toHaveBeenCalledTimes(1));
      expect(toastMock.error).not.toHaveBeenCalled();
      expect((screen.getByPlaceholderText('steerPlaceholder') as HTMLInputElement).value).toBe(
        'use key sk-AAAAAABBBBBBCCCCCCDDDD-0',
      );
    });
  });

  describe('goal controls', () => {
    const goalStatusPosts = () =>
      vi.mocked(fetchWithTimeout).mock.calls.filter(([url]) => url === '/goals/chat-g1/status');
    const goalListReads = () => vi.mocked(fetchWithTimeout).mock.calls.filter(([url]) => url === '/goals/active');

    /** Presses pause on the listed goal and lets the server answer with `reply` once the request is out. */
    async function pressPauseWhenServerAnswers(reply: () => Response) {
      goalActionReply = reply;
      let release: () => void = () => undefined;
      goalActionGate = new Promise<void>((resolve) => (release = resolve));
      render(<BackgroundTasksPanel trigger={<button data-testid="panel-trigger">Open</button>} />);
      fireEvent.click(screen.getByTestId('panel-trigger'));
      await screen.findByText('Refactor database models');
      const goalListReadsBeforeThePress = goalListReads().length;
      fireEvent.click(screen.getByRole('button', { name: 'goalPause' }));
      await waitFor(() => expect(goalStatusPosts()).toHaveLength(1));
      release();
      return { goalListReadsBeforeThePress };
    }

    it('names the goal action that failed, not a task cancel', async () => {
      await pressPauseWhenServerAnswers(() => new Response('boom', { status: 500 }));

      await waitFor(() => expect(toastMock.error).toHaveBeenCalledWith('goalActionFailed_pause'));
      expect(toastMock.error).not.toHaveBeenCalledWith('cancelFailed');
      expect(toastMock.success).not.toHaveBeenCalledWith('goalActionSuccess');
    });

    it('confirms the action once the server took it, naming the goal the panel lists', async () => {
      await pressPauseWhenServerAnswers(() => goalReceipt('paused'));

      await waitFor(() => expect(toastMock.success).toHaveBeenCalledWith('goalActionSuccess'));
      expect(toastMock.error).not.toHaveBeenCalled();
      const [, init] = vi.mocked(fetchWithTimeout).mock.calls.find(([url]) => url === '/goals/chat-g1/status') ?? [];
      expect(JSON.parse(String((init as RequestInit).body))).toEqual({ action: 'pause', goal_id: 'goal-1' });
    });

    it('says the goal has changed, and lists the goals again, when the server refuses a control for a goal that moved on', async () => {
      const { goalListReadsBeforeThePress } = await pressPauseWhenServerAnswers(() =>
        goalRefusal(409, 'goal_state_conflict'),
      );

      await waitFor(() => expect(toastMock.error).toHaveBeenCalledWith('goalActionStale'));
      await waitFor(() => expect(goalListReads().length).toBeGreaterThan(goalListReadsBeforeThePress));
      expect(toastMock.success).not.toHaveBeenCalled();
    });

    it('says the result is not confirmed, and lists the goals again, when no answer comes back', async () => {
      vi.spyOn(console, 'error').mockImplementation(() => undefined);
      const { goalListReadsBeforeThePress } = await pressPauseWhenServerAnswers(() => {
        throw new Error('timed out');
      });

      await waitFor(() => expect(toastMock.error).toHaveBeenCalledWith('goalActionUnconfirmed'));
      await waitFor(() => expect(goalListReads().length).toBeGreaterThan(goalListReadsBeforeThePress));
      expect(toastMock.success).not.toHaveBeenCalled();
    });

    it('says the goal is still finishing its last step when the server refuses the resume', async () => {
      goalStatus = 'paused';
      goalActionReply = () => goalRefusal(409, 'goal_busy');
      render(<BackgroundTasksPanel trigger={<button data-testid="panel-trigger">Open</button>} />);
      fireEvent.click(screen.getByTestId('panel-trigger'));
      await screen.findByText('Refactor database models');

      fireEvent.click(screen.getByRole('button', { name: 'goalResume' }));

      await waitFor(() => expect(toastMock.error).toHaveBeenCalledWith('goalActionBusy'));
      expect(toastMock.error).not.toHaveBeenCalledWith('goalActionFailed_resume');
      await waitFor(() => expect(screen.getByRole('button', { name: 'goalResume' })).toBeEnabled());
    });

    it('asks the server once when a control is pressed twice, and holds the goal controls until it answered', async () => {
      let release: () => void = () => undefined;
      goalActionGate = new Promise<void>((resolve) => (release = resolve));
      render(<BackgroundTasksPanel trigger={<button data-testid="panel-trigger">Open</button>} />);
      fireEvent.click(screen.getByTestId('panel-trigger'));
      await screen.findByText('Refactor database models');

      fireEvent.click(screen.getByRole('button', { name: 'goalPause' }));
      await waitFor(() => expect(screen.getByRole('button', { name: 'goalPause' })).toBeDisabled());
      fireEvent.click(screen.getByRole('button', { name: 'goalPause' }));
      expect(goalStatusPosts()).toHaveLength(1);
      // The goals section comes first; the other cancel buttons belong to tasks, which a goal control does not hold.
      const [goalCancel, ...taskCancels] = screen.getAllByRole('button', { name: 'cancel' });
      expect(goalCancel).toBeDisabled();
      expect(taskCancels.length).toBeGreaterThan(0);
      for (const taskCancel of taskCancels) {
        expect(taskCancel).toBeEnabled();
      }
      expect(screen.getAllByRole('button', { name: 'navigate' })[0]).toBeEnabled();

      release();
      await waitFor(() => expect(toastMock.success).toHaveBeenCalledTimes(1));
      await waitFor(() => expect(screen.getByRole('button', { name: 'goalPause' })).toBeEnabled());
      expect(goalStatusPosts()).toHaveLength(1);
    });
  });
});
