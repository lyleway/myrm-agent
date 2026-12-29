import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import useProviderStore from '@/store/useProviderStore';
import { DeleteProviderDialog } from '../DeleteProviderDialog';

const getProviderUsage = vi.hoisted(() => vi.fn());
const toastMock = vi.hoisted(() => vi.fn());

vi.mock('@/services/provider', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/provider')>()),
  getProviderUsage,
}));

vi.mock('@/hooks/shared/useToast', () => ({
  toast: toastMock,
}));

const stableT = (key: string, values?: Record<string, string | number>) =>
  values ? `${key}:${JSON.stringify(values)}` : key;

vi.mock('use-intl', () => ({
  useLocale: () => 'en',
  useTranslations: () => stableT,
}));

describe('DeleteProviderDialog (R10 unified binding inventory for delete & disable)', () => {
  beforeEach(() => {
    getProviderUsage.mockReset();
    toastMock.mockReset();
    useProviderStore.setState({
      defaultModelConfig: {
        baseModel: {
          primary: { providerId: 'openai', model: 'gpt-4o' },
          fallback: null,
          fallbacks: [{ providerId: 'acme_gw', model: 'acme-chain-local' }],
        },
        liteModel: { primary: null, fallback: null },
        fastModeModel: { primary: { providerId: 'acme_gw', model: 'acme-fast' }, fallback: null },
        routingConfig: null,
        videoFallbackModel: { primary: { providerId: 'acme_gw', model: 'acme-video' }, fallback: null },
        backgroundEvolutionModel: { primary: { providerId: 'acme_gw', model: 'acme-bg' }, fallback: null },
      },
    });
  });

  afterEach(() => {
    cleanup();
  });

  it('lists Agent fallback, MoA preset, fastMode, videoFallback, backgroundEvolution, and fallbacks[] references', async () => {
    getProviderUsage.mockResolvedValue({
      has_usage: true,
      count: 3,
      agents: [{ id: 'a1', name: 'Research Bot', model: 'acme-backup' }],
      bindings: [
        {
          binding_type: 'agent_fallback',
          binding_id: 'a1:fallback',
          label: 'Research Bot',
          provider_id: 'acme_gw',
          model: 'acme-backup',
          deep_link: '/settings/agents?agentId=a1#loadout',
          slot_key: 'fallback',
        },
        {
          binding_type: 'agent_moa_preset',
          binding_id: 'a1:moa:acme_gw:acme-moa',
          label: 'Research Bot',
          provider_id: 'acme_gw',
          model: 'acme-moa',
          deep_link: '/settings/agents?agentId=a1#loadout',
          slot_key: 'moa_preset',
        },
        {
          binding_type: 'default_model_slot',
          binding_id: 'fastModeModel.primary',
          label: 'Fast Mode Model',
          provider_id: 'acme_gw',
          model: 'acme-fast',
          deep_link: '/settings/models?sub=default',
          slot_key: 'fastModeModel.primary',
        },
      ],
    });

    const onConfirm = vi.fn().mockResolvedValue(undefined);
    render(
      <DeleteProviderDialog
        open
        onOpenChange={vi.fn()}
        providerId="acme_gw"
        providerName="Acme GW"
        onConfirm={onConfirm}
      />,
    );

    await waitFor(() => {
      expect(screen.getByTestId('provider-binding-list')).toBeTruthy();
    });

    const listText = screen.getByTestId('provider-binding-list').textContent ?? '';
    expect(listText).toContain('acme-backup');
    expect(listText).toContain('acme-moa');
    expect(listText).toContain('acme-fast');
    expect(listText).toContain('acme-video');
    expect(listText).toContain('acme-bg');
    expect(listText).toContain('acme-chain-local');

    fireEvent.click(screen.getByText('forceDelete'));
    await waitFor(() => {
      expect(onConfirm).toHaveBeenCalledWith(true);
    });
  });

  it('supports disable confirmation mode and invokes onConfirm(true) when references exist', async () => {
    getProviderUsage.mockResolvedValue({
      has_usage: false,
      count: 0,
      agents: [],
      bindings: [],
    });

    const onConfirm = vi.fn().mockResolvedValue(undefined);
    render(
      <DeleteProviderDialog
        open
        onOpenChange={vi.fn()}
        providerId="acme_gw"
        providerName="Acme GW"
        mode="disable"
        onConfirm={onConfirm}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText('forceDisable')).toBeTruthy();
    });

    fireEvent.click(screen.getByText('forceDisable'));
    await waitFor(() => {
      expect(onConfirm).toHaveBeenCalledWith(true);
    });
  });
});
