/** @vitest-environment jsdom */

import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { useSkillDiscovery } from '../useSkillDiscovery';

const services = vi.hoisted(() => ({
  search: vi.fn(),
  preview: vi.fn(),
  install: vi.fn(),
  update: vi.fn(),
  uninstall: vi.fn(),
}));
// The wording a failure without a message of its own falls back to comes from the locale files, never from the hook.
const { translated } = vi.hoisted(() => ({ translated: (key: string) => `translated:${key}` }));

vi.mock('next-intl', () => ({ useTranslations: () => translated }));
vi.mock('@/services/skill', () => ({
  searchDiscoverySkills: services.search,
  listRecommendedSkills: vi.fn(),
  previewDiscoverySkill: services.preview,
  installDiscoverySkill: services.install,
  updateDiscoverySkill: services.update,
  uninstallDiscoverySkill: services.uninstall,
}));

type DiscoveryHook = ReturnType<typeof useSkillDiscovery>;

const NO_MESSAGE = 'a rejection that is not an Error';

/** The calls that report their failure through `installError`, each driving its own service call. */
const CALLS = {
  preview: (hook: DiscoveryHook) => hook.preview('s', 'github'),
  install: (hook: DiscoveryHook) => hook.install('s', 'github'),
  update: (hook: DiscoveryHook) => hook.update('name', 's', 'github'),
  uninstall: (hook: DiscoveryHook) => hook.uninstall('s'),
} as const;

describe('useSkillDiscovery failure wording', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('shows the message a failed call carries', async () => {
    services.search.mockRejectedValue(new Error('registry unreachable'));
    const { result } = renderHook(() => useSkillDiscovery());

    await act(async () => {
      await result.current.search('react');
    });

    expect(result.current.searchError).toBe('registry unreachable');
  });

  it('falls back to the translated wording when a search fails without a message', async () => {
    services.search.mockRejectedValue(NO_MESSAGE);
    const { result } = renderHook(() => useSkillDiscovery());

    await act(async () => {
      await result.current.search('react');
    });

    expect(result.current.searchError).toBe('translated:searchFailed');
  });

  it.each([
    ['preview', 'previewFailed'],
    ['install', 'installFailed'],
    ['update', 'updateFailed'],
    ['uninstall', 'uninstallFailed'],
  ] as const)('falls back to the translated wording when %s rejects without a message', async (action, key) => {
    services[action].mockRejectedValue(NO_MESSAGE);
    const { result } = renderHook(() => useSkillDiscovery());

    await act(async () => {
      await CALLS[action](result.current);
    });

    expect(result.current.installError).toBe(`translated:${key}`);
  });

  it.each([
    ['install', 'installFailed'],
    ['update', 'updateFailed'],
    ['uninstall', 'uninstallFailed'],
  ] as const)('falls back to the translated wording when %s answers without an error text', async (action, key) => {
    services[action].mockResolvedValue({ success: false });
    const { result } = renderHook(() => useSkillDiscovery());

    await act(async () => {
      await CALLS[action](result.current);
    });

    expect(result.current.installError).toBe(`translated:${key}`);
  });
});
