/** @vitest-environment jsdom */
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactElement } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { TooltipProvider } from '@/components/primitives/tooltip';
import type { TestProxyResult } from '@/services/llm-config';
import type { ProviderConfig as ProviderConfigType } from '@/store/config/providerTypes';
import ProviderConfig from '../ProviderConfig';

const { checkModelReachability, testProxyConnection } = vi.hoisted(() => ({
  checkModelReachability: vi.fn(),
  testProxyConnection: vi.fn(),
}));

vi.mock('@/services/llm-config', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/llm-config')>()),
  checkModelReachability,
  testProxyConnection,
}));

// The import dialog asks for the model list when it opens; an answer that never comes keeps it on its loading screen,
// which is all these tests need from it.
vi.mock('@/services/models-dev', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/models-dev')>()),
  getModelsForProvider: () => new Promise(() => {}),
}));

const providerA: ProviderConfigType = {
  id: 'provider-a',
  routingProfile: 'openai',
  name: 'Provider A',
  isBuiltIn: false,
  isEnabled: false,
  apiKeys: [{ id: 'key-a', key: 'sk-a', remark: '', isActive: true }],
  apiUrl: 'https://a.test/v1',
  availableModels: ['shared-model'],
  enabledModels: [],
  providerType: 'openai-like',
  egressProxy: 'http://proxy-a.test:8080',
};

// Both providers list a model with the same name, as real providers do (the same open-weight model behind several
// gateways): that is how state kept for one provider's model ends up on the other provider's row.
const providerB: ProviderConfigType = {
  ...providerA,
  id: 'provider-b',
  name: 'Provider B',
  apiKeys: [{ id: 'key-b', key: 'sk-b', remark: '', isActive: true }],
  apiUrl: 'https://b.test/v1',
  egressProxy: 'http://proxy-b.test:8080',
};

const onChange = vi.fn();
const onValidateModel = vi.fn();
const onToggleEnabled = vi.fn();

// One stable tree whose only difference between renders is the `provider` prop, as in ModelServiceSection: the panel
// is rendered without a key, so a provider switch is a re-render of the same instance.
function panel(provider: ProviderConfigType): ReactElement {
  return (
    <TooltipProvider>
      <ProviderConfig
        provider={provider}
        onChange={onChange}
        onValidateModel={onValidateModel}
        onToggleEnabled={onToggleEnabled}
      />
    </TooltipProvider>
  );
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((settle) => {
    resolve = settle;
  });
  return { promise, resolve };
}

describe('ProviderConfig when the selected provider changes', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    checkModelReachability.mockResolvedValue({ reachable: true, latency_ms: 5, cached: false });
    onToggleEnabled.mockResolvedValue(true);
  });

  describe('model rows', () => {
    it('shows no validation result of the previous provider', async () => {
      onValidateModel.mockResolvedValue({ success: false, message: 'invalid key for A' });
      const user = userEvent.setup();
      const view = render(panel(providerA));

      await user.click(screen.getByRole('switch'));
      expect(await screen.findByText('invalid key for A')).toBeInTheDocument();

      view.rerender(panel(providerB));

      expect(screen.queryByText('invalid key for A')).not.toBeInTheDocument();
    });

    it('is not held in a loading state by a validation still running for the previous provider', async () => {
      const validation = deferred<{ success: boolean; message?: string }>();
      onValidateModel.mockReturnValue(validation.promise);
      const user = userEvent.setup();
      const view = render(panel(providerA));

      await user.click(screen.getByRole('switch'));
      expect(screen.getByRole('switch')).toBeDisabled();

      view.rerender(panel(providerB));

      expect(screen.getByRole('switch')).toBeEnabled();

      await act(async () => {
        validation.resolve({ success: true });
      });
    });

    it('ignores a validation answer that lands after the switch', async () => {
      const validation = deferred<{ success: boolean; message?: string }>();
      onValidateModel.mockReturnValue(validation.promise);
      const user = userEvent.setup();
      const view = render(panel(providerA));

      await user.click(screen.getByRole('switch'));
      view.rerender(panel(providerB));
      await act(async () => {
        validation.resolve({ success: false, message: 'late answer for A' });
      });

      expect(screen.queryByText('late answer for A')).not.toBeInTheDocument();
    });

    it('drops a half-typed model name', async () => {
      const user = userEvent.setup();
      const view = render(panel(providerA));

      await user.click(screen.getByRole('button', { name: 'addModel' }));
      await user.type(screen.getByPlaceholderText('modelNamePlaceholder'), 'typed-for-a');
      expect(screen.getByPlaceholderText('modelNamePlaceholder')).toHaveValue('typed-for-a');

      view.rerender(panel(providerB));

      expect(screen.queryByPlaceholderText('modelNamePlaceholder')).not.toBeInTheDocument();
      await user.click(screen.getByRole('button', { name: 'addModel' }));
      expect(screen.getByPlaceholderText('modelNamePlaceholder')).toHaveValue('');
    });

    it('opens the import dialog of the next provider with an empty search box', async () => {
      const user = userEvent.setup();
      const view = render(panel(providerA));

      await user.click(screen.getByRole('button', { name: 'getModels' }));
      await user.type(await screen.findByPlaceholderText('searchPlaceholder'), 'gpt');
      await user.click(screen.getByRole('button', { name: 'cancel' }));

      view.rerender(panel(providerB));

      await user.click(screen.getByRole('button', { name: 'getModels' }));
      expect(await screen.findByPlaceholderText('searchPlaceholder')).toHaveValue('');
    });
  });

  describe('API keys', () => {
    it('does not offer a key typed for the previous provider to the next one', async () => {
      const user = userEvent.setup();
      const view = render(panel(providerA));

      await user.click(screen.getByRole('button', { name: 'addKey' }));
      await user.type(screen.getByPlaceholderText('apiKeyInputPlaceholder'), 'sk-typed-for-a');

      view.rerender(panel(providerB));

      expect(screen.queryByPlaceholderText('apiKeyInputPlaceholder')).not.toBeInTheDocument();
      await user.click(screen.getByRole('button', { name: 'addKey' }));
      expect(screen.getByPlaceholderText('apiKeyInputPlaceholder')).toHaveValue('');
      expect(onChange).not.toHaveBeenCalled();
    });

    it('adds a key to the provider that is shown when the form is submitted', async () => {
      const user = userEvent.setup();
      render(panel(providerB));

      await user.click(screen.getByRole('button', { name: 'addKey' }));
      await user.type(screen.getByPlaceholderText('apiKeyInputPlaceholder'), '  sk-new-for-b  ');
      await user.click(screen.getByRole('button', { name: 'addKey' }));

      expect(onChange).toHaveBeenCalledTimes(1);
      const saved: ProviderConfigType = onChange.mock.calls[0][0];
      expect(saved.id).toBe('provider-b');
      expect(saved.apiKeys.map((key) => key.key)).toEqual(['sk-b', 'sk-new-for-b']);
      expect(screen.queryByPlaceholderText('apiKeyInputPlaceholder')).not.toBeInTheDocument();
    });

    // What was learned about a key outlives a visit to another provider; the panel as a whole is not rebuilt per
    // provider, because rebuilding it would send every active key of the provider that comes into view to its
    // provider again.
    it('probes each key once, not again when its provider comes back into view', async () => {
      const withModels = (provider: ProviderConfigType): ProviderConfigType => ({
        ...provider,
        enabledModels: ['shared-model'],
      });
      const view = render(panel(withModels(providerA)));
      await waitFor(() => expect(checkModelReachability).toHaveBeenCalledTimes(1));

      view.rerender(panel(withModels(providerB)));
      await waitFor(() => expect(checkModelReachability).toHaveBeenCalledTimes(2));

      view.rerender(panel(withModels(providerA)));
      await act(async () => {});

      expect(checkModelReachability).toHaveBeenCalledTimes(2);
      expect(checkModelReachability.mock.calls.map(([request]) => request.api_key)).toEqual(['sk-a', 'sk-b']);
    });
  });

  describe('egress proxy', () => {
    it('drops the proxy test result of the previous provider', async () => {
      testProxyConnection.mockResolvedValue({ success: true, latency_ms: 12, error: null });
      const user = userEvent.setup();
      const view = render(panel(providerA));

      await user.click(screen.getByTestId('egress-proxy-test-button'));
      expect(await screen.findByTestId('egress-proxy-result')).toBeInTheDocument();

      view.rerender(panel(providerB));

      expect(screen.queryByTestId('egress-proxy-result')).not.toBeInTheDocument();
    });

    it('is not held in a testing state by a proxy test still running for the previous provider', async () => {
      const probe = deferred<TestProxyResult>();
      testProxyConnection.mockReturnValue(probe.promise);
      const user = userEvent.setup();
      const view = render(panel(providerA));

      await user.click(screen.getByTestId('egress-proxy-test-button'));
      expect(screen.getByTestId('egress-proxy-test-button')).toBeDisabled();

      view.rerender(panel(providerB));
      expect(screen.getByTestId('egress-proxy-test-button')).toBeEnabled();

      await act(async () => {
        probe.resolve({ success: false, error: 'late answer for A' });
      });

      expect(screen.queryByTestId('egress-proxy-result')).not.toBeInTheDocument();
    });
  });
});
