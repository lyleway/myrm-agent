import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import useProviderStore from '@/store/useProviderStore';
import ModelInfoCard from '../ModelInfoCard';

const getModelsForProvider = vi.hoisted(() => vi.fn());
const toastMock = vi.hoisted(() => vi.fn());

vi.mock('@/services/models-dev', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/models-dev')>()),
  getModelsForProvider,
}));

vi.mock('@/hooks/shared/useToast', () => ({
  toast: toastMock,
}));

vi.mock('@/components/features/settings/JsonEditor', () => ({
  default: () => <div data-testid="json-editor" />,
}));

vi.mock('@/components/features/settings/default-model/TemperatureSlider', () => ({
  default: () => <div data-testid="temperature-slider" />,
}));

const stableT = (key: string) => key;

vi.mock('use-intl', () => ({
  useTranslations: () => stableT,
}));

describe('ModelInfoCard — R4 max_output_tokens override & unknown 128K fallback disclosure', () => {
  const setModelInfo = vi.fn();

  beforeEach(() => {
    setModelInfo.mockReset();
    toastMock.mockReset();
    getModelsForProvider.mockReset();
    useProviderStore.setState({
      providers: [
        {
          id: 'custom_gw',
          routingProfile: 'openai',
          name: 'Custom GW',
          isBuiltIn: false,
          isEnabled: true,
          apiKeys: [{ id: 'k1', key: 'sk-test', remark: '', isActive: true }],
          apiUrl: 'https://gw.example.test/v1',
          enabledModels: ['mystery-model'],
          availableModels: ['mystery-model'],
          providerType: 'openai-like',
        },
      ],
      customModelInfo: {},
      discoveredModelInfo: {},
      setModelInfo,
    });
  });

  afterEach(() => {
    cleanup();
  });

  it('discloses the 128K fallback estimate when context window is unknown and saves max_output_tokens overrides', async () => {
    getModelsForProvider.mockResolvedValue({
      provider: null,
      models: [],
      source: 'models.dev',
    });

    render(
      <ModelInfoCard
        providerId="custom_gw"
        model="mystery-model"
        providerType="openai-like"
        apiUrl="https://gw.example.test/v1"
        apiKey="sk-test"
      />,
    );

    await waitFor(() => {
      expect(screen.getByText('defaultContextFallbackHint')).toBeInTheDocument();
    });

    const inputs = screen.getAllByRole('spinbutton');
    // inputs[0] = max_input_tokens, inputs[1] = max_output_tokens
    fireEvent.change(inputs[1], { target: { value: '32768' } });
    fireEvent.click(screen.getByRole('button', { name: /save/i }));

    expect(setModelInfo).toHaveBeenCalledWith(
      'custom_gw',
      'mystery-model',
      expect.objectContaining({
        source: 'user',
        max_output_tokens: 32768,
      }),
    );
  });

  it('hides the 128K fallback disclosure when the model has a declared context window', async () => {
    getModelsForProvider.mockResolvedValue({
      provider: null,
      models: [
        {
          id: 'mystery-model',
          name: 'Mystery Model',
          limit: { context: 200000, output: 16384 },
        },
      ],
      source: 'models.dev',
    });

    render(
      <ModelInfoCard
        providerId="custom_gw"
        model="mystery-model"
        providerType="openai-like"
        apiUrl="https://gw.example.test/v1"
        apiKey="sk-test"
      />,
    );

    await waitFor(() => {
      const inputs = screen.getAllByRole('spinbutton');
      expect(inputs[0]).toHaveAttribute('placeholder', '200000');
      expect(inputs[1]).toHaveAttribute('placeholder', '16384');
    });
    expect(screen.queryByText('defaultContextFallbackHint')).not.toBeInTheDocument();
  });

  it('warns when user-entered context window exceeds an endpoint-confirmed hard limit', async () => {
    useProviderStore.setState({
      discoveredModelInfo: {
        'custom_gw::https://gw.example.test/v1::mystery-model': {
          providerId: 'custom_gw',
          apiUrl: 'https://gw.example.test/v1',
          model: 'mystery-model',
          observedAt: '2026-12-29T00:00:00Z',
          source: 'llamacpp_props',
          max_input_tokens: 16384,
          is_hard_limit: true,
        },
      },
    });
    getModelsForProvider.mockResolvedValue({
      provider: null,
      models: [],
      source: 'models.dev',
    });

    render(
      <ModelInfoCard
        providerId="custom_gw"
        model="mystery-model"
        providerType="openai-like"
        apiUrl="https://gw.example.test/v1"
        apiKey="sk-test"
      />,
    );

    const inputs = screen.getAllByRole('spinbutton');
    fireEvent.change(inputs[0], { target: { value: '65536' } });

    await waitFor(() => {
      expect(screen.getByText('contextExceedsHardLimitHint')).toBeInTheDocument();
    });
  });

  it('persists tri-state vision overrides (undefined Auto / true On / false Off)', async () => {
    getModelsForProvider.mockResolvedValue({
      provider: null,
      models: [],
      source: 'models.dev',
    });

    render(
      <ModelInfoCard
        providerId="custom_gw"
        model="mystery-model"
        providerType="openai-like"
        apiUrl="https://gw.example.test/v1"
        apiKey="sk-test"
      />,
    );

    const autoBtn = screen.getByRole('button', { name: 'visionModeAuto' });
    const onBtn = screen.getByRole('button', { name: 'visionModeEnabled' });
    const offBtn = screen.getByRole('button', { name: 'visionModeDisabled' });

    expect(autoBtn).toHaveAttribute('aria-pressed', 'true');

    // Switch to explicit false (Force Off)
    fireEvent.click(offBtn);
    expect(offBtn).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(screen.getByRole('button', { name: /save/i }));
    expect(setModelInfo).toHaveBeenLastCalledWith(
      'custom_gw',
      'mystery-model',
      expect.objectContaining({ source: 'user', supports_vision: false }),
    );

    // Switch to explicit true (Force On)
    fireEvent.click(onBtn);
    expect(onBtn).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(screen.getByRole('button', { name: /save/i }));
    expect(setModelInfo).toHaveBeenLastCalledWith(
      'custom_gw',
      'mystery-model',
      expect.objectContaining({ source: 'user', supports_vision: true }),
    );

    // Reset back to Auto (undefined) -> sanitizeUserOverrideRecord clears empty override to null
    fireEvent.click(autoBtn);
    expect(autoBtn).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(screen.getByRole('button', { name: /save/i }));
    expect(setModelInfo).toHaveBeenLastCalledWith('custom_gw', 'mystery-model', null);
  });
});
