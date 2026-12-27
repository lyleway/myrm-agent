import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it } from 'vitest';
import type { ContextBudget } from '@/store/chat/types/contextMetrics';
import {
  mockChatState,
  mockConfigState,
  renderIndicator,
  rerenderIndicator,
  resetIndicatorKit,
} from './contextUsageIndicatorKit';

describe('ContextUsageIndicator', () => {
  beforeEach(resetIndicatorKit);

  describe('rendering conditions', () => {
    it('renders the ring indicator when context budget exists', () => {
      renderIndicator();
      expect(screen.getByRole('status')).toBeInTheDocument();
    });

    it('does not render when showContextUsage is false', () => {
      mockConfigState.showContextUsage = false;
      const { container } = renderIndicator();
      expect(container.firstChild).toBeNull();
    });

    it('does not render when current_tokens is 0', () => {
      mockChatState.messages = [
        {
          role: 'assistant' as const,
          contextBudget: {
            current_tokens: 0,
            max_context_tokens: 128000,
            usage_percent: 0,
            health_status: 'healthy' as const,
          },
        },
      ];
      const { container } = renderIndicator();
      expect(container.firstChild).toBeNull();
    });

    it('does not render when no assistant messages with contextBudget', () => {
      mockChatState.messages = [{ role: 'user' as const }] as typeof mockChatState.messages;
      const { container } = renderIndicator();
      expect(container.firstChild).toBeNull();
    });
  });

  describe('health status dot', () => {
    it('shows emerald dot for healthy status', () => {
      renderIndicator();
      const dot = screen.getByRole('status').querySelector('[aria-hidden="true"]');
      expect(dot).toBeInTheDocument();
      expect(dot?.className).toContain('bg-emerald-500');
    });

    it('shows amber dot for warning status', () => {
      mockChatState.messages = [
        {
          role: 'assistant' as const,
          contextBudget: {
            current_tokens: 96000,
            max_context_tokens: 128000,
            usage_percent: 75,
            health_status: 'warning' as const,
          },
        },
      ];
      renderIndicator();
      const dot = screen.getByRole('status').querySelector('[aria-hidden="true"]');
      expect(dot).toBeInTheDocument();
      expect(dot?.className).toContain('bg-amber-500');
    });

    it('shows rose dot for critical status', () => {
      mockChatState.messages = [
        {
          role: 'assistant' as const,
          contextBudget: {
            current_tokens: 120000,
            max_context_tokens: 128000,
            usage_percent: 93.75,
            health_status: 'critical' as const,
          },
        },
      ];
      renderIndicator();
      const dot = screen.getByRole('status').querySelector('[aria-hidden="true"]');
      expect(dot).toBeInTheDocument();
      expect(dot?.className).toContain('bg-rose-500');
    });

    it('hides dot when status is inactive (no health_status)', () => {
      mockChatState.messages = [
        {
          role: 'assistant' as const,
          contextBudget: {
            current_tokens: 5000,
            max_context_tokens: 128000,
            usage_percent: 3.9,
            health_status: undefined,
          },
        },
      ] as unknown as typeof mockChatState.messages;
      renderIndicator();
      const dot = screen.getByRole('status').querySelector('[aria-hidden="true"]');
      expect(dot).toBeNull();
    });
  });

  describe('usage levels', () => {
    it('uses amber stroke color at 75%+ usage', () => {
      mockChatState.messages = [
        {
          role: 'assistant' as const,
          contextBudget: {
            current_tokens: 96000,
            max_context_tokens: 128000,
            usage_percent: 75,
            health_status: 'warning' as const,
          },
        },
      ];
      renderIndicator();
      const circles = screen.getByRole('status').querySelectorAll('circle');
      const progressCircle = circles[1];
      expect(progressCircle?.getAttribute('stroke')).toBe('#f59e0b');
    });

    it('uses red stroke color at 90%+ usage', () => {
      mockChatState.messages = [
        {
          role: 'assistant' as const,
          contextBudget: {
            current_tokens: 120000,
            max_context_tokens: 128000,
            usage_percent: 93.75,
            health_status: 'critical' as const,
          },
        },
      ];
      renderIndicator();
      const circles = screen.getByRole('status').querySelectorAll('circle');
      const progressCircle = circles[1];
      expect(progressCircle?.getAttribute('stroke')).toBe('#ef4444');
    });

    it('shows context breakdown when breakdown fields are present', async () => {
      const user = userEvent.setup();
      mockChatState.messages = [
        {
          role: 'assistant' as const,
          contextBudget: {
            current_tokens: 118000,
            max_context_tokens: 128000,
            usage_percent: 92.2,
            health_status: 'critical' as const,
            messages_estimated_tokens: 112000,
            bound_tools_overhead_tokens: 6000,
            other_tokens: 0,
          },
        },
      ];
      renderIndicator();
      await user.click(screen.getByRole('status'));
      expect(await screen.findByText('breakdownTitle')).toBeInTheDocument();
      expect(screen.getByTestId('context-budget-breakdown')).toBeInTheDocument();
      expect(screen.getByText('breakdownMessages')).toBeInTheDocument();
      expect(screen.getByText('breakdownTools')).toBeInTheDocument();
      expect(screen.getByText('breakdownTotal')).toBeInTheDocument();
    });

    it('shows fine-grained AgentLens 6-category breakdown and health zone badge', async () => {
      const user = userEvent.setup();
      mockChatState.messages = [
        {
          role: 'assistant' as const,
          contextBudget: {
            current_tokens: 45000,
            max_context_tokens: 128000,
            usage_percent: 35.1,
            health_status: 'healthy' as const,
            messages_estimated_tokens: 20000,
            system_prompt_tokens: 5000,
            memory_tokens: 3000,
            workspace_rules_tokens: 2000,
            mcp_tools_tokens: 8000,
            skills_tools_tokens: 4000,
            builtin_tools_tokens: 3000,
          } as ContextBudget,
        },
      ];
      renderIndicator();
      await user.click(screen.getByRole('status'));
      expect(await screen.findByText('breakdownTitle')).toBeInTheDocument();
      expect(screen.getByTestId('context-budget-breakdown')).toBeInTheDocument();
      expect(screen.getByText('breakdownMessages')).toBeInTheDocument();
      expect(screen.getByText('breakdownSystemPrompt')).toBeInTheDocument();
      expect(screen.getByText('breakdownMemory')).toBeInTheDocument();
      expect(screen.getByText('breakdownWorkspaceRules')).toBeInTheDocument();
      expect(screen.getByText('breakdownMcpTools')).toBeInTheDocument();
      expect(screen.getByText('breakdownSkillsTools')).toBeInTheDocument();
      expect(screen.getByText('breakdownBuiltinTools')).toBeInTheDocument();
      expect(screen.getByText('optimalZone')).toBeInTheDocument();
    });
  });

  describe('unknown window state and mid-chat model switching', () => {
    it('omits progress arc, percentage, zone badge, and fork button when window_source is unknown', async () => {
      const user = userEvent.setup();
      mockChatState.messages = [
        {
          role: 'assistant' as const,
          contextBudget: {
            current_tokens: 45000,
            max_context_tokens: 128000,
            usage_percent: 0,
            health_status: 'healthy' as const,
            window_source: 'unknown' as const,
            messages_estimated_tokens: 40000,
            bound_tools_overhead_tokens: 5000,
            other_tokens: 0,
          },
        },
      ];
      renderIndicator();

      const status = screen.getByRole('status');
      expect(status).toHaveAttribute('data-window-state', 'unknown');
      // Only the neutral background track circle is rendered; no fake percentage progress arc.
      expect(status.querySelectorAll('circle')).toHaveLength(1);

      await user.click(status);
      expect(await screen.findByTestId('context-budget-breakdown')).toBeInTheDocument();
      expect(screen.queryByText('optimalZone')).not.toBeInTheDocument();
      expect(screen.queryByText('warningZone')).not.toBeInTheDocument();
      expect(screen.queryByText('criticalZone')).not.toBeInTheDocument();
      expect(screen.queryByTestId('sparkline-weather-badge')).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'forkNewTopic' })).not.toBeInTheDocument();
    });

    it('clears the stale denominator on mid-chat model switch and restores on the next turn', () => {
      mockChatState.agentConfig = {
        modelSelection: { providerId: 'openai', model: 'gpt-4o' },
      };
      mockChatState.messages = [
        {
          role: 'assistant' as const,
          modelName: 'openai/gpt-4o',
          contextBudget: {
            current_tokens: 96000,
            max_context_tokens: 128000,
            usage_percent: 75,
            health_status: 'warning' as const,
            window_source: 'declared' as const,
          },
        },
      ];

      const view = renderIndicator();
      expect(screen.getByRole('status')).toHaveAttribute('data-window-state', 'known');
      expect(screen.getByRole('status').querySelectorAll('circle')).toHaveLength(2);

      // Switch active model without receiving a reply yet: stale denominator must be cleared.
      mockChatState.agentConfig = {
        modelSelection: { providerId: 'anthropic', model: 'claude-sonnet-4-5' },
      };
      rerenderIndicator(view);
      expect(screen.getByRole('status')).toHaveAttribute('data-window-state', 'switched');
      expect(screen.getByRole('status').querySelectorAll('circle')).toHaveLength(1);

      // Once a new assistant reply arrives for the new model, known percentage resumes cleanly.
      mockChatState.messages = [
        ...mockChatState.messages,
        {
          role: 'assistant' as const,
          modelName: 'anthropic/claude-sonnet-4-5',
          contextBudget: {
            current_tokens: 100000,
            max_context_tokens: 200000,
            usage_percent: 50,
            health_status: 'healthy' as const,
            window_source: 'declared' as const,
          },
        },
      ];
      rerenderIndicator(view);
      expect(screen.getByRole('status')).toHaveAttribute('data-window-state', 'known');
      expect(screen.getByRole('status').querySelectorAll('circle')).toHaveLength(2);
    });
  });
});
