import type { ComponentProps } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { AutonomyLimit } from '@/components/features/settings/sections/integration/externalAgentModel';
import type { AgentListItem } from '@/services/agent';
import KanbanExecutorFields from '../KanbanExecutorFields';

const runnable = vi.hoisted(() => ({ value: { allowed: true, agents: [] as string[] } }));
const autonomy = vi.hoisted(() => ({ value: 'none' as AutonomyLimit | null }));

vi.mock('../useRunnableExternalAgents', async () => ({
  ...(await vi.importActual<typeof import('../useRunnableExternalAgents')>('../useRunnableExternalAgents')),
  useRunnableExternalAgents: () => runnable.value,
}));
vi.mock('../useExternalAgentAutonomy', () => ({
  useExternalAgentAutonomy: () => autonomy.value,
  useExternalAgentAskProof: () => true,
}));

type Props = ComponentProps<typeof KanbanExecutorFields>;

function renderFields(overrides: Partial<Props> = {}) {
  const props: Props = {
    agents: [{ id: 'writer', name: 'Writer' } as AgentListItem],
    enabledModels: [{ providerId: 'openai', providerName: 'OpenAI', model: 'gpt-5' }],
    agentId: '',
    modelOverride: '',
    goalMode: false,
    goalMaxTurns: null,
    externalAgent: '',
    externalMode: 'safe',
    onAgentIdChange: vi.fn(),
    onModelOverrideChange: vi.fn(),
    onGoalModeChange: vi.fn(),
    onGoalMaxTurnsChange: vi.fn(),
    onExternalAgentChange: vi.fn(),
    onExternalModeChange: vi.fn(),
    ...overrides,
  };
  render(<KanbanExecutorFields {...props} />);
  return props;
}

describe('KanbanExecutorFields', () => {
  beforeEach(() => {
    runnable.value = { allowed: true, agents: [] };
    autonomy.value = 'none';
  });

  it('shows only the built-in agent controls while there is no external agent to choose', () => {
    renderFields();

    expect(screen.queryByTestId('kanban-create-executor-select')).toBeNull();
    expect(screen.getByText('selectAgent')).toBeTruthy();
    expect(screen.getByTestId('kanban-create-model-select')).toBeTruthy();
    expect(screen.getByText('goalMode')).toBeTruthy();
  });

  it('puts the executor choice in front of the built-in controls once an external agent can be chosen', async () => {
    runnable.value = { allowed: true, agents: ['claude', 'codex'] };
    const props = renderFields();

    const select = screen.getByTestId('kanban-create-executor-select') as HTMLSelectElement;
    expect([...select.options].map((option) => option.value)).toEqual(['', 'claude', 'codex']);
    expect(select.options[0].textContent).toBe('executorBuiltIn');
    expect(screen.getByTestId('kanban-create-model-select')).toBeTruthy();

    await userEvent.selectOptions(select, 'claude');
    expect(props.onExternalAgentChange).toHaveBeenCalledWith('claude');
  });

  it('drops the built-in agent, model and goal mode once an external agent is chosen, and says why', () => {
    runnable.value = { allowed: true, agents: ['claude'] };
    renderFields({ externalAgent: 'claude' });

    expect((screen.getByTestId('kanban-create-executor-select') as HTMLSelectElement).value).toBe('claude');
    expect(screen.getByText('executorExternalHint')).toBeTruthy();
    expect(screen.queryByText('selectAgent')).toBeNull();
    expect(screen.queryByTestId('kanban-create-model-select')).toBeNull();
    expect(screen.queryByText('goalMode')).toBeNull();
  });

  it('has no permission mode while the built-in worker runs the task', () => {
    runnable.value = { allowed: true, agents: ['claude'] };
    renderFields();
    expect(screen.queryByTestId('kanban-create-external-mode')).toBeNull();
  });

  it('offers the permission mode next to the chosen external agent, asking first unless told otherwise', () => {
    runnable.value = { allowed: true, agents: ['claude'] };
    renderFields({ externalAgent: 'claude' });

    expect((screen.getByTestId('kanban-create-external-mode') as HTMLSelectElement).value).toBe('safe');
  });

  it('leaves the permission mode out for an agent the choice means nothing for', () => {
    runnable.value = { allowed: true, agents: ['aider'] };
    autonomy.value = null;
    renderFields({ externalAgent: 'aider' });

    expect(screen.queryByTestId('kanban-create-external-mode')).toBeNull();
  });

  it('hands the task back to the built-in controls with the empty choice', async () => {
    runnable.value = { allowed: true, agents: ['claude'] };
    const props = renderFields({ externalAgent: 'claude' });

    await userEvent.selectOptions(screen.getByTestId('kanban-create-executor-select'), '');

    expect(props.onExternalAgentChange).toHaveBeenCalledWith('');
  });

  it('still shows the chosen agent after it can no longer be chosen, so the form never shows a different executor than it submits', () => {
    runnable.value = { allowed: false, agents: [] };
    renderFields({ externalAgent: 'claude' });

    const select = screen.getByTestId('kanban-create-executor-select') as HTMLSelectElement;
    expect(select.value).toBe('claude');
  });
});
