/** @vitest-environment jsdom */
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { Message } from '@/store/chat/types';
import useChatStore from '@/store/useChatStore';

const mocks = vi.hoisted(() => ({
  getBudgetStatus: vi.fn(),
  fetchModelPricing: vi.fn(),
  sandbox: false,
  local: true,
  isMobile: false,
}));

const stableT = (key: string, params?: Record<string, unknown>) =>
  params ? `${key}:${JSON.stringify(params)}` : key;
vi.mock('next-intl', () => ({
  useTranslations: () => stableT,
}));
vi.mock('@/services/budget', () => ({ getBudgetStatus: () => mocks.getBudgetStatus() }));
vi.mock('@/services/pricing', () => ({ fetchModelPricing: (...args: unknown[]) => mocks.fetchModelPricing(...args) }));
vi.mock('@/lib/deploy-mode', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/deploy-mode')>()),
  isSandbox: () => mocks.sandbox,
  isLocalMode: () => mocks.local,
}));
vi.mock('@/hooks/billing/useEntitlements', () => ({ useEntitlements: () => ({ entitlements: null }) }));
vi.mock('@/hooks/billing/useBillingCatalog', () => ({ useBillingCatalog: () => ({ catalog: null }) }));
vi.mock('@/hooks/ui/useMediaQuery', () => ({ useIsMobile: () => mocks.isMobile }));

import { ComposerTelemetryPill } from '../ComposerTelemetryPill';

describe('ComposerTelemetryPill', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.sandbox = false;
    mocks.local = true;
    mocks.isMobile = false;
    mocks.getBudgetStatus.mockResolvedValue({ enabled: false, status: 'disabled', usage_pct: 0, session_cost_usd: 0, today_cost_usd: 0 });
    mocks.fetchModelPricing.mockResolvedValue({
      models: {
        'model-a': {
          model: 'model-a',
          input_cost_per_mtoken: 3,
          output_cost_per_mtoken: 15,
          cache_read_cost_per_mtoken: 0.3,
          cache_read_discount: 0.9,
          supports_prompt_caching: true,
        },
      },
    });
    useChatStore.setState({
      chatId: 'chat-1',
      messages: [],
      selectedModels: { base: 'model-a' } as unknown as ReturnType<typeof useChatStore.getState>['selectedModels'],
    });
  });

  it('returns null when there are no tokens, no spend, and no budget alert', () => {
    const { container } = render(<ComposerTelemetryPill />);
    expect(container.firstChild).toBeNull();
  });

  it('aggregates usage/cost in one pill and switches inline to the pricing tab with zero nested popovers', async () => {
    useChatStore.setState({
      messages: [
        {
          messageId: 'm-1',
          chatId: 'chat-1',
          role: 'assistant',
          content: 'done',
          createdAt: new Date(),
          costUsd: 0.0123,
          usage: {
            total_tokens: 12400,
            prompt_tokens: 10000,
            cached_tokens: 8000,
            net_savings_usd: 0.005,
            has_effective_cache: true,
          },
        } as unknown as Message,
      ],
    });

    render(<ComposerTelemetryPill />);
    const pill = screen.getByTestId('composer-telemetry-pill');
    expect(pill).toHaveTextContent('12.4K');
    expect(pill).toHaveTextContent('80%');
    expect(pill).toHaveTextContent('$0.012');

    // Pricing API is NOT called until the user selects the pricing tab.
    expect(mocks.fetchModelPricing).not.toHaveBeenCalled();

    fireEvent.click(pill);
    expect(await screen.findByText('overviewTab')).toBeInTheDocument();
    expect(screen.getByText('sessionSpend')).toBeInTheDocument();
    expect(mocks.fetchModelPricing).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'pricingTab' }));
    await waitFor(() => expect(mocks.fetchModelPricing).toHaveBeenCalledWith('model-a'));
    expect(await screen.findByText('$3.00 / 1M')).toBeInTheDocument();
    // Single popover dialog surface only — zero nested popovers.
    expect(document.querySelectorAll('[data-radix-popper-content-wrapper]')).toHaveLength(1);
  });
});
