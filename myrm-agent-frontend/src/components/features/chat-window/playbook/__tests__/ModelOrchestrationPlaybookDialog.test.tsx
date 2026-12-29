/**
 * @vitest-environment jsdom
 */
import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi, beforeEach } from 'vitest';
import React from 'react';

const mockPush = vi.fn();
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: mockPush, replace: vi.fn(), prefetch: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => '/',
}));

const stableT = (key: string, values?: Record<string, unknown>) => {
  if (values && values.title) {
    return `${key}:${String(values.title)}`;
  }
  return key;
};

vi.mock('use-intl', () => ({
  useTranslations: () => stableT,
}));

vi.mock('sonner', () => ({
  toast: {
    success: vi.fn(),
    error: vi.fn(),
  },
}));

const mockUseProviderStore = vi.fn();
vi.mock('@/store/useProviderStore', () => ({
  default: (selector: (s: unknown) => unknown) => mockUseProviderStore(selector),
}));

import { ModelOrchestrationPlaybookDialog } from '../ModelOrchestrationPlaybookDialog';

describe('ModelOrchestrationPlaybookDialog', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('renders dialog tabs and content when opened', () => {
    mockUseProviderStore.mockImplementation((selector: (s: Record<string, unknown>) => unknown) => {
      const state = {
        providers: [],
        defaultModelConfig: null,
        getEnabledModels: () => [
          { providerId: 'anthropic', providerName: 'Anthropic', model: 'claude-3-5-sonnet' },
          { providerId: 'deepseek', providerName: 'DeepSeek', model: 'deepseek-chat' },
        ],
        setBaseModel: vi.fn(),
        setLiteModel: vi.fn(),
        setRoutingEnabled: vi.fn(),
        setRoutingLightModel: vi.fn(),
        setRoutingReasoningModel: vi.fn(),
        setAutoMoaReasoning: vi.fn(),
      };
      return selector(state);
    });

    render(<ModelOrchestrationPlaybookDialog open={true} onOpenChange={vi.fn()} />);
    expect(screen.getByText('title')).toBeDefined();
    expect(screen.getByText('tabRecipes')).toBeDefined();
    expect(screen.getByText('tabPrinciples')).toBeDefined();
    expect(screen.getByText('tabEconomics')).toBeDefined();
  });
});
