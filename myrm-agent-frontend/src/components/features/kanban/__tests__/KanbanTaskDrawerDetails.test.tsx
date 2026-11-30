import { beforeEach, describe, it, expect, vi } from 'vitest';
import type { ComponentProps } from 'react';
import type { AbstractIntlMessages } from 'next-intl';
import { cleanup, render, screen, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { KanbanTask, TaskStatus } from '@/services/kanban';
import type { AgentListItem } from '@/services/agent';
import blockedReasons from '@shared/config/kanban_blocked_reasons.json';
import zh from '../../../../../locales/zh.json';
import { TaskDetailsSection } from '../KanbanTaskDrawerDetails';

const stableT = (key: string) => key;

vi.mock('../KanbanMarkdown', () => ({
  default: ({ children }: { children: string }) => <span>{children}</span>,
}));

const runnable = vi.hoisted(() => ({ value: { allowed: true, agents: [] as string[] } }));

vi.mock('../useRunnableExternalAgents', async () => ({
  ...(await vi.importActual<typeof import('../useRunnableExternalAgents')>('../useRunnableExternalAgents')),
  useRunnableExternalAgents: () => runnable.value,
}));

vi.mock('@/services/kanban', () => ({
  KANBAN_SOURCE_CHAT_METADATA_KEY: 'source_chat_id',
  hasKanbanCompletionIntent: () => false,
  completionCriteriaToText: (value: unknown) => String(value ?? ''),
}));

function makeTask(overrides: Partial<KanbanTask> = {}): KanbanTask {
  return {
    task_id: 'task-detail-1',
    board_id: 'board-1',
    title: 'Detail Task',
    description: '',
    status: 'ready' as TaskStatus,
    priority: 'normal',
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
    children_total: 0,
    children_done: 0,
    comment_count: 0,
    created_at: '2026-05-29T00:00:00Z',
    updated_at: '2026-05-29T00:00:00Z',
    ...overrides,
  };
}

type SectionProps = ComponentProps<typeof TaskDetailsSection>;

function renderSection(
  task: KanbanTask,
  onRequireApprovalChange = vi.fn(),
  editingSkills = false,
  overrides: Partial<SectionProps> = {},
) {
  return render(
    <TaskDetailsSection
      task={task}
      agentName={null}
      progressPill={null}
      editingTimeout={false}
      setEditingTimeout={() => {}}
      timeoutValue={null}
      setTimeoutValue={() => {}}
      handleSaveTimeout={() => {}}
      editingSkills={editingSkills}
      setEditingSkills={() => {}}
      skillsText=""
      setSkillsText={() => {}}
      handleSaveSkills={() => {}}
      editingCriteria={false}
      setEditingCriteria={() => {}}
      criteriaText=""
      setCriteriaText={() => {}}
      savingCriteria={false}
      handleSaveCriteria={() => {}}
      assignedAgent={null}
      agents={[]}
      handleAgentChange={() => {}}
      handleExecutorChange={() => {}}
      enabledModels={[]}
      editingModel={false}
      setEditingModel={() => {}}
      modelValue=""
      setModelValue={() => {}}
      handleSaveModel={() => {}}
      handleRequireApprovalChange={onRequireApprovalChange}
      t={stableT}
      {...overrides}
    />,
  );
}

describe('TaskDetailsSection approval gate', () => {
  it('renders an editable checkbox for active statuses', () => {
    renderSection(makeTask({ status: 'ready' }));
    expect(screen.getByTestId('kanban-detail-require-approval')).toBeTruthy();
  });

  it('shows checked state when require_approval is on', () => {
    renderSection(makeTask({ status: 'running', require_approval: true }));
    const checkbox = screen.getByTestId('kanban-detail-require-approval') as HTMLInputElement;
    expect(checkbox.checked).toBe(true);
  });

  it('calls handler on toggle with the new value', () => {
    const onChange = vi.fn();
    renderSection(makeTask({ status: 'ready', require_approval: false }), onChange);
    fireEvent.click(screen.getByTestId('kanban-detail-require-approval'));
    expect(onChange).toHaveBeenCalledWith(true);
  });

  it('hides the checkbox and shows a read-only badge for IN_REVIEW tasks', () => {
    renderSection(makeTask({ status: 'in_review', require_approval: true }));
    expect(screen.queryByTestId('kanban-detail-require-approval')).toBeNull();
    expect(screen.getByText('requireApproval')).toBeTruthy();
  });

  it('renders nothing for locked statuses without require_approval', () => {
    renderSection(makeTask({ status: 'completed', require_approval: false }));
    expect(screen.queryByTestId('kanban-detail-require-approval')).toBeNull();
    expect(screen.queryByText('requireApproval')).toBeNull();
  });
});

describe('TaskDetailsSection running skill notice', () => {
  it('shows a notice when editing skills on a running task', () => {
    renderSection(makeTask({ status: 'running' }), vi.fn(), true);
    expect(screen.getByText('skillsRunningNotice')).toBeTruthy();
  });

  it('hides the notice for non-running tasks', () => {
    renderSection(makeTask({ status: 'ready' }), vi.fn(), true);
    expect(screen.queryByText('skillsRunningNotice')).toBeNull();
  });
});

describe('TaskDetailsSection blocked reason', () => {
  const blockedTask = (reason: string) => makeTask({ status: 'blocked', block_kind: 'human', blocked_reason: reason });

  it('shows a dependency merge failure in the interface language', () => {
    renderSection(blockedTask(blockedReasons.parentMergeFailed));
    expect(screen.getByText('blockedReason.parentMergeFailed')).toBeTruthy();
    expect(screen.queryByText(/Merging a dependency/)).toBeNull();
  });

  it('shows a usage-limit wait and a batch pause in the interface language, not the server marker', () => {
    renderSection(blockedTask(blockedReasons.usageLimit));
    expect(screen.getByText('blockedReason.usageLimit')).toBeTruthy();
    cleanup();

    renderSection(blockedTask(blockedReasons.batchPause));
    expect(screen.getByText('blockedReason.batchPause')).toBeTruthy();
    expect(screen.queryByText(blockedReasons.batchPause)).toBeNull();
  });

  it('shows any other reason as written', () => {
    renderSection(blockedTask('Waiting for the reviewer'));
    expect(screen.getByText('Waiting for the reviewer')).toBeTruthy();
  });

  it('names the kind of block in the interface language instead of the raw kind', () => {
    renderSection(makeTask({ status: 'blocked', block_kind: 'scheduled', blocked_reason: 'Waiting for the reviewer' }));
    expect(screen.getByText('blockKind.scheduled')).toBeTruthy();
    expect(screen.queryByText('scheduled')).toBeNull();
  });

  it('shows a scheduled usage-limit wait in Chinese, with neither the English sentence nor the raw kind', async () => {
    const { createTranslator } = await vi.importActual<typeof import('next-intl')>('next-intl');
    const t = createTranslator({ locale: 'zh', messages: zh as AbstractIntlMessages, namespace: 'kanban' });
    renderSection(
      makeTask({ status: 'blocked', block_kind: 'scheduled', blocked_reason: blockedReasons.usageLimit }),
      vi.fn(),
      false,
      { t: t as (key: string) => string },
    );

    const line = screen.getByText('正在等待模型用量额度重置，重置后自动继续').closest('p');
    expect(line?.textContent).toContain('定时恢复');
    expect(line?.textContent).not.toMatch(/scheduled|usage limit/i);
  });

  it('falls back to the blocked status label when the block has no kind', () => {
    renderSection(makeTask({ status: 'blocked', block_kind: null, blocked_reason: 'Waiting for the reviewer' }));
    expect(screen.getByText('Waiting for the reviewer').closest('p')?.textContent).toContain('status.blocked');
  });

  it('shows no block notice on a task that left the blocked column, even if it still carries a reason', () => {
    renderSection(
      makeTask({
        status: 'ready',
        block_kind: 'scheduled',
        blocked_reason: 'Waiting for the reviewer',
        scheduled_until: '2026-08-10T00:00:00Z',
      }),
    );
    expect(screen.queryByText('Waiting for the reviewer')).toBeNull();
    expect(screen.queryByText('blockKind.scheduled')).toBeNull();
    expect(screen.queryByText(/autoUnblockAt/)).toBeNull();
  });
});

describe('TaskDetailsSection inline editors', () => {
  it('opens the timeout editor from a native button', async () => {
    const setEditingTimeout = vi.fn();
    const setTimeoutValue = vi.fn();
    renderSection(makeTask({ max_runtime_seconds: 300 }), vi.fn(), false, { setEditingTimeout, setTimeoutValue });

    const chip = screen.getByRole('button', { name: /^timeoutLabel:/ });
    expect(chip.tagName).toBe('BUTTON');
    expect(chip.getAttribute('type')).toBe('button');

    await userEvent.click(chip);
    expect(setTimeoutValue).toHaveBeenCalledWith(300);
    expect(setEditingTimeout).toHaveBeenCalledWith(true);
  });

  it('opens the skills editor from a native button that lists every skill', async () => {
    const setEditingSkills = vi.fn();
    const setSkillsText = vi.fn();
    renderSection(makeTask({ extra_skill_ids: ['web-search', 'code-review'] }), vi.fn(), false, {
      setEditingSkills,
      setSkillsText,
    });

    const chip = screen.getByText('web-search').closest('button') as HTMLButtonElement;
    expect(chip.textContent).toContain('code-review');
    expect(chip.tagName).toBe('BUTTON');

    await userEvent.click(chip);
    expect(setSkillsText).toHaveBeenCalledWith('web-search, code-review');
    expect(setEditingSkills).toHaveBeenCalledWith(true);
  });

  it('opens the model editor from a native button', async () => {
    const setEditingModel = vi.fn();
    const setModelValue = vi.fn();
    renderSection(makeTask({ model_override: 'openai/gpt-5' }), vi.fn(), false, { setEditingModel, setModelValue });

    const chip = screen.getByRole('button', { name: /^modelLabel: openai\/gpt-5$/ });
    expect(chip.tagName).toBe('BUTTON');

    await userEvent.click(chip);
    expect(setModelValue).toHaveBeenCalledWith('openai/gpt-5');
    expect(setEditingModel).toHaveBeenCalledWith(true);
  });

  it('keeps the criteria card keyboard-operable: Enter and Space open the editor', async () => {
    const setEditingCriteria = vi.fn();
    const setCriteriaText = vi.fn();
    renderSection(makeTask({ completion_criteria: 'tests pass' }), vi.fn(), false, {
      setEditingCriteria,
      setCriteriaText,
    });

    const card = screen.getByText('tests pass').closest('[role="button"]') as HTMLElement;
    expect(card.tabIndex).toBe(0);

    card.focus();
    await userEvent.keyboard('{Enter}');
    expect(setCriteriaText).toHaveBeenLastCalledWith('tests pass');
    expect(setEditingCriteria).toHaveBeenCalledTimes(1);

    await userEvent.keyboard(' ');
    expect(setEditingCriteria).toHaveBeenCalledTimes(2);
  });
});

describe('TaskDetailsSection executor', () => {
  const writer = { id: 'writer', name: 'Writer' } as AgentListItem;
  const model = { providerId: 'openai', providerName: 'OpenAI', model: 'gpt-5' };
  const builtInControls = { agents: [writer], enabledModels: [model] };

  beforeEach(() => {
    runnable.value = { allowed: true, agents: [] };
  });

  it('offers no executor choice while there is no external agent to choose and none is set', () => {
    renderSection(makeTask(), vi.fn(), false, builtInControls);

    expect(screen.queryByTestId('kanban-task-executor-select')).toBeNull();
    expect(screen.getByTestId('kanban-task-agent-select')).toBeTruthy();
  });

  it('hands a task to an external agent, and back to the built-in agent with an empty choice', async () => {
    runnable.value = { allowed: true, agents: ['claude', 'codex'] };
    const handleExecutorChange = vi.fn();
    renderSection(makeTask(), vi.fn(), false, { handleExecutorChange });

    const select = screen.getByTestId('kanban-task-executor-select') as HTMLSelectElement;
    expect([...select.options].map((option) => option.value)).toEqual(['', 'claude', 'codex']);

    await userEvent.selectOptions(select, 'codex');
    expect(handleExecutorChange).toHaveBeenLastCalledWith('codex');

    cleanup();
    renderSection(makeTask({ external_agent: 'codex' }), vi.fn(), false, { handleExecutorChange });
    await userEvent.selectOptions(screen.getByTestId('kanban-task-executor-select'), '');
    expect(handleExecutorChange).toHaveBeenLastCalledWith(null);
  });

  it('hides what only the built-in agent uses once a task runs on an external agent, and says why', () => {
    runnable.value = { allowed: true, agents: ['claude'] };
    renderSection(makeTask({ external_agent: 'claude' }), vi.fn(), false, builtInControls);

    expect((screen.getByTestId('kanban-task-executor-select') as HTMLSelectElement).value).toBe('claude');
    expect(screen.getByText('executorExternalHint')).toBeTruthy();
    expect(screen.queryByTestId('kanban-task-agent-select')).toBeNull();
    expect(screen.queryByRole('button', { name: /modelLabel/ })).toBeNull();
    expect(screen.queryByRole('button', { name: /skillsLabel/ })).toBeNull();
  });

  it('says, without offering to change it, that the external agent of a task acts without asking', () => {
    runnable.value = { allowed: true, agents: ['claude'] };
    renderSection(makeTask({ external_agent: 'claude', external_permission_mode: 'allow_all' }));

    expect(screen.getByTestId('kanban-task-external-autonomous').textContent).toBe('executorExternalAutonomous');
    expect(screen.queryByTestId('kanban-create-external-mode')).toBeNull();
  });

  it.each([
    ['asks first', { external_agent: 'claude', external_permission_mode: 'safe' as const }],
    ['was made before the choice existed', { external_agent: 'claude' }],
  ])('says nothing of acting without asking for a task whose agent %s', (_, overrides) => {
    runnable.value = { allowed: true, agents: ['claude'] };
    renderSection(makeTask(overrides));

    expect(screen.queryByTestId('kanban-task-external-autonomous')).toBeNull();
  });

  it('keeps the built-in agent controls for a task that does not run on an external agent', () => {
    runnable.value = { allowed: true, agents: ['claude'] };
    renderSection(makeTask(), vi.fn(), false, builtInControls);

    expect(screen.getByTestId('kanban-task-agent-select')).toBeTruthy();
    expect(screen.getByRole('button', { name: /modelLabel/ })).toBeTruthy();
    expect(screen.getByRole('button', { name: /skillsLabel/ })).toBeTruthy();
    expect(screen.queryByText('executorExternalHint')).toBeNull();
  });

  it('still lists the agent a task runs on after the agent was disabled in Settings', () => {
    runnable.value = { allowed: true, agents: ['codex'] };
    renderSection(makeTask({ external_agent: 'claude' }));

    const select = screen.getByTestId('kanban-task-executor-select') as HTMLSelectElement;
    expect([...select.options].map((option) => option.value)).toEqual(['', 'claude', 'codex']);
    expect(select.value).toBe('claude');
  });

  it('locks the choice of a goal mode task, which only the built-in agent can run', () => {
    runnable.value = { allowed: true, agents: ['claude'] };
    renderSection(makeTask({ goal_mode: true }));

    const select = screen.getByTestId('kanban-task-executor-select') as HTMLSelectElement;
    expect(select.disabled).toBe(true);
    expect(select.title).toBe('executorGoalModeHint');
  });

  it('shows but locks the agent of a connection that may not direct external agents, and says why', () => {
    runnable.value = { allowed: false, agents: [] };
    renderSection(makeTask({ external_agent: 'claude' }));

    const select = screen.getByTestId('kanban-task-executor-select') as HTMLSelectElement;
    expect(select.value).toBe('claude');
    expect(select.disabled).toBe(true);
    expect(screen.getByText('executorRemoteHint')).toBeTruthy();
    expect(screen.queryByText('executorExternalHint')).toBeNull();
  });
});
