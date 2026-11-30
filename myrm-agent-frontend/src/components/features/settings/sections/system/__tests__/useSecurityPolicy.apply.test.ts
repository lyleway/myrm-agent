import { renderHook, act } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { useSecurityPolicy } from '../useSecurityPolicy';
import { toast } from '@/lib/utils/toast';

const { mockSet, mockGet } = vi.hoisted(() => ({
  mockSet: vi.fn(),
  mockGet: vi.fn((_key: string): unknown => null),
}));

vi.mock('@/lib/utils/toast', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

vi.mock('@/services/config', () => ({
  getConfigSyncManager: () => ({
    set: mockSet,
    get: mockGet,
    ensureKeyLoaded: async () => true,
    subscribe: () => () => {},
  }),
}));

vi.mock('@/store/useProviderStore', () => ({
  default: () => ({ providers: {}, getEnabledModels: () => [] }),
}));

vi.mock('../securityPolicyUtils', () => ({
  flattenPermissions: (permissions: Record<string, string>) =>
    Object.entries(permissions).map(([pattern, action]) => ({ pattern, action })),
  buildPermissions: (rules: { pattern: string; action: string }[]) =>
    Object.fromEntries(rules.map(({ pattern, action }) => [pattern, action])),
  DEFAULT_CONFIG: { approvalTimeoutSeconds: 120, permissions: {} },
  createEmptyRule: () => ({ pattern: '', action: 'ask' }),
  DOMAIN_PATTERN: /^(\*\.)?[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}$/i,
  deriveCapabilityMatrix: (given?: Record<string, string>) => given ?? { web_egress: 'allow' },
  syncCapabilityActionToRules: (rules: unknown[]) => rules,
}));

const t = (key: string) => key;

async function setupHook() {
  const rendered = renderHook(() => useSecurityPolicy(t));
  await act(async () => {
    await Promise.resolve();
  });
  return rendered;
}

const savedValue = () => mockSet.mock.calls.at(-1)?.[1] as Record<string, unknown>;

describe('useSecurityPolicy – a chosen profile', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('applies every setting the profile carries and saves them together', async () => {
    const { result } = await setupHook();

    act(() => {
      result.current.handleProfileSelect({
        configJson: {
          pathPolicy: { allowedRoots: ['/work'] },
          approvalTimeoutSeconds: 90,
          approvalTimeoutBehavior: 'allow',
          networkAllowlist: ['example.com'],
          networkBlocklist: ['bad.example'],
          commandDenylist: ['rm -rf*'],
          domainHitlEnabled: false,
          injectionPolicy: 'fail_closed',
          planConfirmEnabled: true,
          yoloModeEnabled: true,
          autoReviewEnabled: false,
        },
      });
    });

    expect(result.current).toMatchObject({
      allowedRoots: ['/work'],
      timeout: 90,
      timeoutBehavior: 'allow',
      networkAllowlist: ['example.com'],
      networkBlocklist: ['bad.example'],
      commandDenylist: ['rm -rf*'],
      domainHitlEnabled: false,
      injectionPolicy: 'fail_closed',
      planConfirmEnabled: true,
      yoloModeEnabled: true,
      autoReviewEnabled: false,
    });
    expect(mockSet).toHaveBeenCalledTimes(1);
    expect(savedValue()).toMatchObject({
      pathPolicy: { allowedRoots: ['/work'] },
      approvalTimeoutSeconds: 90,
      approvalTimeoutBehavior: 'allow',
      networkAllowlist: ['example.com'],
      networkBlocklist: ['bad.example'],
      commandDenylist: ['rm -rf*'],
      domainHitlEnabled: false,
      injectionPolicy: 'fail_closed',
      planConfirmEnabled: true,
      yoloModeEnabled: true,
      autoReviewEnabled: false,
    });
    expect(toast.success).toHaveBeenCalledWith('profile.loaded');
  });

  it('applies the rules of the profile with the capability matrix they give', async () => {
    const { result } = await setupHook();

    act(() => {
      result.current.handleProfileSelect({
        configJson: { permissions: { 'git push*': 'deny' }, capabilityMatrix: { web_egress: 'deny' } },
      });
    });

    expect(result.current.rules).toEqual([{ pattern: 'git push*', action: 'deny' }]);
    expect(result.current.capabilityMatrix).toEqual({ web_egress: 'deny' });
    expect(savedValue().permissions).toEqual({ 'git push*': 'deny' });
  });

  it('leaves what the profile does not carry as it was, and clears the trusted roots', async () => {
    const { result } = await setupHook();
    act(() => {
      result.current.handleAddRoot('/kept-until-a-profile');
      result.current.handleTimeoutChange('200');
    });
    vi.clearAllMocks();

    act(() => {
      result.current.handleProfileSelect({ configJson: {} });
    });

    expect(result.current.allowedRoots).toEqual([]);
    expect(result.current.timeout).toBe(200);
    expect(savedValue().pathPolicy).toBeUndefined();
    expect(savedValue().approvalTimeoutSeconds).toBe(200);
  });
});

describe('useSecurityPolicy – a generated policy', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('applies the parts it carries and saves them', async () => {
    const { result } = await setupHook();

    act(() => {
      result.current.handleNLApply({
        permissions: { 'curl*': 'ask' },
        pathPolicy: { allowedRoots: ['/data'] },
        networkAllowlist: ['api.example.com'],
        networkBlocklist: ['tracker.example'],
        commandDenylist: ['shutdown*'],
        domainHitlEnabled: 0,
        planConfirmEnabled: 1,
      });
    });

    expect(result.current).toMatchObject({
      rules: [{ pattern: 'curl*', action: 'ask' }],
      allowedRoots: ['/data'],
      networkAllowlist: ['api.example.com'],
      networkBlocklist: ['tracker.example'],
      commandDenylist: ['shutdown*'],
      domainHitlEnabled: false,
      planConfirmEnabled: true,
    });
    expect(savedValue().permissions).toEqual({ 'curl*': 'ask' });
    expect(savedValue()).toMatchObject({
      pathPolicy: { allowedRoots: ['/data'] },
      networkAllowlist: ['api.example.com'],
      networkBlocklist: ['tracker.example'],
      commandDenylist: ['shutdown*'],
      domainHitlEnabled: false,
      planConfirmEnabled: true,
    });
  });

  it('keeps the trusted roots and the lists it does not carry', async () => {
    const { result } = await setupHook();
    act(() => {
      result.current.handleAddRoot('/mine');
      result.current.handleAddDomain('keep.example.com');
    });
    vi.clearAllMocks();

    act(() => {
      result.current.handleNLApply({ planConfirmEnabled: false });
    });

    expect(result.current.allowedRoots).toEqual(['/mine']);
    expect(result.current.networkAllowlist).toEqual(['keep.example.com']);
    expect(result.current.planConfirmEnabled).toBe(false);
    expect(savedValue()).toMatchObject({
      pathPolicy: { allowedRoots: ['/mine'] },
      networkAllowlist: ['keep.example.com'],
      planConfirmEnabled: false,
    });
  });
});
