/** @vitest-environment jsdom */
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { AgentConfig } from '@/store/chat/types';

const state = vi.hoisted(() => ({
  push: vi.fn(),
  toast: vi.fn(),
  fetchAgent: vi.fn(),
  toggleConfigPanel: vi.fn(),
  setAgentConfig: vi.fn(),
  chat: {
    actionMode: 'agent' as 'agent' | 'fast',
    agentConfig: null as AgentConfig | null,
    loading: false,
  },
  presets: [
    { id: 'preset-research', name: 'Researcher', icon: 'Search', skillIds: ['web'], systemPrompt: 'sys' },
  ],
  custom: [{ id: 'custom-1', name: 'My Long Custom Assistant Name', skill_ids: [], mcp_ids: [] }],
}));

const stableT = (key: string) => key;
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: state.push }) }));
vi.mock('next-intl', () => ({
  useTranslations: () => stableT,
  useLocale: () => 'en',
}));
vi.mock('@/hooks/shared/useToast', () => ({ toast: state.toast }));
vi.mock('@/components/features/message-input-actions/AgentIndicatorAvatar', () => ({
  AgentIndicatorAvatar: () => <span data-testid="avatar" />,
}));
vi.mock('@/hooks/agent/useAgentPicker', () => ({
  useAgentPicker: ({
    onSelectPreset,
    onSelectCustomAgent,
  }: {
    onSelectPreset: (p: unknown) => void;
    onSelectCustomAgent: (a: unknown) => void;
  }) => ({
    presetAgents: state.presets,
    customAgents: state.custom,
    handlePresetClick: onSelectPreset,
    handleCustomAgentClick: onSelectCustomAgent,
  }),
}));
vi.mock('@/store/useAgentStore', () => ({
  default: Object.assign(() => ({}), { getState: () => ({ fetchAgent: state.fetchAgent }) }),
}));
vi.mock('@/store/useChatStore', () => ({
  default: (selector: (s: unknown) => unknown) =>
    selector({
      ...state.chat,
      setAgentConfig: state.setAgentConfig,
      toggleConfigPanel: state.toggleConfigPanel,
    }),
}));
vi.mock('@/components/primitives/dropdown-menu', () => ({
  DropdownMenu: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  DropdownMenuTrigger: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  DropdownMenuContent: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  DropdownMenuLabel: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  DropdownMenuSeparator: () => <hr />,
  DropdownMenuItem: ({ children, onClick }: { children: React.ReactNode; onClick?: () => void }) => (
    <button type="button" onClick={onClick}>
      {children}
    </button>
  ),
}));

import { AgentIdentityChip } from '../AgentIdentityChip';

describe('AgentIdentityChip', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    state.chat = { actionMode: 'agent', agentConfig: null, loading: false };
    state.fetchAgent.mockResolvedValue(null);
  });

  it('shows the default agent name on hero variant and hides in fast mode', () => {
    const { rerender } = render(<AgentIdentityChip variant="hero" />);
    expect(screen.getByTestId('agent-identity-chip')).toHaveTextContent('default');

    state.chat.actionMode = 'fast';
    rerender(<AgentIdentityChip variant="hero" />);
    expect(screen.queryByTestId('agent-identity-chip')).toBeNull();
  });

  it('shows the full agent name without 5-character truncation and resets to default', () => {
    state.chat.agentConfig = {
      agentId: 'custom-1',
      agentName: 'My Long Custom Assistant Name',
      selectedSkillIds: [],
      selectedMcpNames: [],
      systemPrompt: '',
      useGlobalInstruction: true,
      enabledBuiltinTools: ['wiki'],
    };

    render(<AgentIdentityChip variant="header" />);
    expect(screen.getByTestId('agent-identity-chip')).toHaveTextContent('My Long Custom Assistant Name');

    fireEvent.click(screen.getByText('resetDefault'));
    expect(state.setAgentConfig).toHaveBeenCalledWith(null);

    fireEvent.click(screen.getByText('wikiSettings'));
    expect(state.push).toHaveBeenCalledWith('/settings/wiki?agentId=custom-1');

    fireEvent.click(screen.getByText('openConfigPanel'));
    expect(state.toggleConfigPanel).toHaveBeenCalledOnce();

    fireEvent.click(screen.getByText('manageAgents'));
    expect(state.push).toHaveBeenCalledWith('/settings/agents');
  });

  it('ignores stale fetch responses when switching agents quickly', async () => {
    let resolveFirst!: (value: unknown) => void;
    let resolveSecond!: (value: unknown) => void;
    state.fetchAgent
      .mockImplementationOnce(() => new Promise((r) => (resolveFirst = r)))
      .mockImplementationOnce(() => new Promise((r) => (resolveSecond = r)));

    render(<AgentIdentityChip variant="header" />);
    fireEvent.click(screen.getByText('Researcher'));
    fireEvent.click(screen.getByText('My Long Custom Assistant Name'));

    resolveSecond(null);
    await waitFor(() => expect(state.setAgentConfig).toHaveBeenCalledTimes(1));
    expect(state.setAgentConfig).toHaveBeenLastCalledWith(expect.objectContaining({ agentId: 'custom-1' }));

    resolveFirst(null);
    await Promise.resolve();
    expect(state.setAgentConfig).toHaveBeenCalledTimes(1);
  });
});
