/** @vitest-environment jsdom */
import { act, fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const mockGetTemplates = vi.fn();
const mockInstantiateTemplateWithMetrics = vi.fn();
const mockSetInputMessage = vi.fn();
const mockPush = vi.fn();
const chatState = vi.hoisted(() => ({ messages: [] as unknown[], inputMessage: '' }));

const stableT = (key: string, params?: Record<string, unknown>) => {
  if (params?.name) {
    return `${key}:${params.name}`;
  }
  return key;
};

vi.mock('next-intl', () => ({
  useTranslations: () => stableT,
}));

vi.mock('@/services/agentTemplates', () => ({
  getTemplates: (...args: unknown[]) => mockGetTemplates(...args),
}));

vi.mock('@/services/templateSummon', () => ({
  instantiateTemplateWithMetrics: (...args: unknown[]) => mockInstantiateTemplateWithMetrics(...args),
}));

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: mockPush }),
}));

vi.mock('@/store/useChatStore', () => {
  const useChatStore = (selector: (state: typeof chatState) => unknown) => selector(chatState);
  useChatStore.getState = () => ({
    inputMessage: chatState.inputMessage,
    setInputMessage: (message: string) => mockSetInputMessage(message),
  });
  return { default: useChatStore };
});

vi.mock('sonner', () => ({
  toast: {
    success: vi.fn(),
    error: vi.fn(),
    warning: vi.fn(),
    info: vi.fn(),
    promise: vi.fn(),
    loading: vi.fn(),
    dismiss: vi.fn(),
    message: vi.fn(),
  },
}));

import { ExpertSummonPopover } from '../ExpertSummonPopover';

const TEAM_TEMPLATE = {
  id: 'team-arch',
  name: 'Architecture Squad',
  agent_type: 'team',
  description: 'Lead architects and reviewers',
  use_cases: ['Review system refactoring plan'],
};

describe('ExpertSummonPopover', () => {
  beforeEach(() => {
    mockGetTemplates.mockReset();
    mockInstantiateTemplateWithMetrics.mockReset();
    mockSetInputMessage.mockReset();
    mockPush.mockReset();
    chatState.messages = [];
    chatState.inputMessage = '';
    localStorage.clear();
  });

  it('opens expert summon popover and searches templates', async () => {
    mockGetTemplates.mockResolvedValue([
      {
        id: 'team-qa',
        name: 'QA Audit Squad',
        agent_type: 'team',
        description: 'End-to-end testing and quality control',
        use_cases: ['Verify checkout flow'],
      },
    ]);

    mockInstantiateTemplateWithMetrics.mockResolvedValue({ id: 'agent-qa-456' });

    const { container } = render(<ExpertSummonPopover />);

    const triggerBtn = screen.getByTestId('expert-summon-popover-trigger');
    await act(async () => {
      fireEvent.click(triggerBtn);
    });

    const menu = screen.getByTestId('expert-summon-popover-menu');
    expect(menu).toBeInTheDocument();
    expect(container).not.toContainElement(menu);
    expect(screen.getByPlaceholderText('searchPlaceholder')).toHaveFocus();
    expect(await screen.findByText('QA Audit Squad')).toBeInTheDocument();

    const summonBtn = screen.getByRole('button', { name: /summonButton/i });
    await act(async () => {
      fireEvent.click(summonBtn);
    });

    expect(mockInstantiateTemplateWithMetrics).toHaveBeenCalledWith(
      expect.objectContaining({
        templateId: 'team-qa',
        surface: 'flow_pad_inline',
      }),
    );
    expect(mockSetInputMessage).toHaveBeenCalledWith('Verify checkout flow');
    expect(mockPush).toHaveBeenCalledWith('/chat?agentId=agent-qa-456');
  });

  it('keeps a draft in place when a template is summoned from the popover', async () => {
    chatState.inputMessage = 'my own draft';
    mockGetTemplates.mockResolvedValue([TEAM_TEMPLATE]);
    mockInstantiateTemplateWithMetrics.mockResolvedValue({ id: 'agent-new-123' });

    render(<ExpertSummonPopover />);
    await act(async () => {
      fireEvent.click(screen.getByTestId('expert-summon-popover-trigger'));
    });
    await act(async () => {
      fireEvent.click(await screen.findByText('Review system refactoring plan'));
    });

    expect(mockSetInputMessage).not.toHaveBeenCalled();
    expect(mockPush).toHaveBeenCalledWith('/chat?agentId=agent-new-123');
  });
});
