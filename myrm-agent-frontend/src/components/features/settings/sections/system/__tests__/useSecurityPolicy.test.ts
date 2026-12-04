import { useEffect } from 'react';
import { renderHook, act } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { useSecurityPolicy } from '../useSecurityPolicy';
import { toast } from '@/lib/utils/toast';

const { mockSet, mockGet, mockEnsureKeyLoaded, mockSubscribe } = vi.hoisted(() => ({
  mockSet: vi.fn(),
  mockGet: vi.fn((_key: string): unknown => null),
  mockEnsureKeyLoaded: vi.fn(async (_key: string) => true),
  mockSubscribe: vi.fn(() => () => {}),
}));

vi.mock('@/lib/utils/toast', () => ({
  toast: {
    success: vi.fn(),
    error: vi.fn(),
    info: vi.fn(),
  },
}));

vi.mock('@/services/config', () => ({
  getConfigSyncManager: () => ({
    set: mockSet,
    get: mockGet,
    ensureKeyLoaded: mockEnsureKeyLoaded,
    subscribe: mockSubscribe,
  }),
}));

vi.mock('@/store/useProviderStore', () => ({
  default: () => ({
    providers: {},
    getEnabledModels: () => [],
  }),
}));

vi.mock('../securityPolicyUtils', () => ({
  flattenPermissions: () => [],
  buildPermissions: () => ({}),
  DEFAULT_CONFIG: { approvalTimeoutSeconds: 120 },
  createEmptyRule: () => ({ pattern: '', action: 'ask' }),
  DOMAIN_PATTERN: /^(\*\.)?[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}$/i,
  deriveCapabilityMatrix: () => ({
    knowledge_read: 'allow',
    knowledge_write: 'ask',
    web_egress: 'allow',
    candidate_create: 'allow',
    remote_tools: 'ask',
    local_filesystem: 'ask',
  }),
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

describe('useSecurityPolicy – command denylist toast feedback', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('shows toast.success when adding a valid command pattern', async () => {
    const { result } = await setupHook();

    act(() => {
      result.current.handleAddCommandPattern('git push --force*');
    });

    expect(toast.success).toHaveBeenCalledWith('commandPatternAdded');
    expect(mockSet).toHaveBeenCalledWith(
      'securityConfig',
      expect.objectContaining({
        commandDenylist: ['git push --force*'],
      }),
    );
  });

  it('shows toast.success when removing a command pattern', async () => {
    const { result } = await setupHook();

    act(() => {
      result.current.handleAddCommandPattern('*DROP DATABASE*');
    });
    vi.clearAllMocks();

    act(() => {
      result.current.handleRemoveCommandPattern(0);
    });

    expect(toast.success).toHaveBeenCalledWith('commandPatternRemoved');
    expect(mockSet).toHaveBeenCalledWith(
      'securityConfig',
      expect.objectContaining({
        commandDenylist: [],
      }),
    );
  });

  it('shows toast.error for invalid pattern (single char, no glob)', async () => {
    const { result } = await setupHook();

    act(() => {
      result.current.handleAddCommandPattern('a');
    });

    expect(toast.error).toHaveBeenCalledWith('invalidCommandPattern');
    expect(toast.success).not.toHaveBeenCalled();
    expect(mockSet).not.toHaveBeenCalled();
  });

  it('shows toast.error for duplicate pattern', async () => {
    const { result } = await setupHook();

    act(() => {
      result.current.handleAddCommandPattern('rm -rf*');
    });
    vi.clearAllMocks();

    act(() => {
      result.current.handleAddCommandPattern('rm -rf*');
    });

    expect(toast.error).toHaveBeenCalledWith('duplicateCommandPattern');
    expect(toast.success).not.toHaveBeenCalled();
  });

  it('accepts single-char pattern with glob wildcard', async () => {
    const { result } = await setupHook();

    act(() => {
      result.current.handleAddCommandPattern('*');
    });

    expect(toast.success).toHaveBeenCalledWith('commandPatternAdded');
    expect(toast.error).not.toHaveBeenCalled();
  });

  it('trims whitespace before processing', async () => {
    const { result } = await setupHook();

    act(() => {
      result.current.handleAddCommandPattern('  git push --force*  ');
    });

    expect(toast.success).toHaveBeenCalledWith('commandPatternAdded');
    expect(mockSet).toHaveBeenCalledWith(
      'securityConfig',
      expect.objectContaining({
        commandDenylist: ['git push --force*'],
      }),
    );
  });

  it('ignores empty or whitespace-only input silently', async () => {
    const { result } = await setupHook();

    act(() => {
      result.current.handleAddCommandPattern('');
    });
    act(() => {
      result.current.handleAddCommandPattern('   ');
    });

    expect(toast.success).not.toHaveBeenCalled();
    expect(toast.error).not.toHaveBeenCalled();
    expect(mockSet).not.toHaveBeenCalled();
  });
});

describe('useSecurityPolicy – capability surface matrix', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('updates capability matrix and calls syncManager when surface action changes', async () => {
    const { result } = await setupHook();

    act(() => {
      result.current.handleCapabilityChange('knowledge_write', 'deny');
    });

    expect(result.current.capabilityMatrix.knowledge_write).toBe('deny');
    expect(toast.success).toHaveBeenCalledWith('capabilitySurfaceSaved');
    expect(mockSet).toHaveBeenCalledWith(
      'securityConfig',
      expect.objectContaining({
        capabilityMatrix: expect.objectContaining({
          knowledge_write: 'deny',
        }),
      }),
    );
  });

  it('applies capability preset matrix correctly', async () => {
    const { result } = await setupHook();

    const autonomousPreset = {
      knowledge_read: 'allow' as const,
      knowledge_write: 'allow' as const,
      web_egress: 'allow' as const,
      candidate_create: 'allow' as const,
      remote_tools: 'allow' as const,
      local_filesystem: 'allow' as const,
    };

    act(() => {
      result.current.handleCapabilityPresetApply(autonomousPreset);
    });

    expect(result.current.capabilityMatrix).toEqual(autonomousPreset);
    expect(toast.success).toHaveBeenCalledWith('capabilityPresetApplied');
    expect(mockSet).toHaveBeenCalledWith(
      'securityConfig',
      expect.objectContaining({
        capabilityMatrix: autonomousPreset,
      }),
    );
  });
});

describe('useSecurityPolicy – stored policy', () => {
  const STORED = {
    permissions: {},
    approvalTimeoutSeconds: 123,
    approvalTimeoutBehavior: 'allow',
    pathPolicy: { allowedRoots: ['/srv/trusted'] },
    commandDenylist: ['rm -rf /stored*'],
    injectionPolicy: 'fail_closed',
    planConfirmEnabled: true,
  };

  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    mockGet.mockImplementation(() => null);
    mockEnsureKeyLoaded.mockImplementation(async () => true);
  });

  it('stays unloaded until the manager has the stored policy, then shows it', async () => {
    let known: (value: boolean) => void = () => {};
    mockEnsureKeyLoaded.mockImplementation(() => new Promise<boolean>((resolve) => (known = resolve)));
    mockGet.mockImplementation(() => STORED);

    const { result } = renderHook(() => useSecurityPolicy(t));
    await act(async () => {
      await Promise.resolve();
    });
    expect(result.current.loaded).toBe(false);

    await act(async () => {
      known(true);
    });

    expect(mockEnsureKeyLoaded).toHaveBeenCalledWith('securityConfig');
    expect(result.current.loaded).toBe(true);
    expect(result.current.timeout).toBe(123);
    expect(result.current.allowedRoots).toEqual(['/srv/trusted']);
    expect(result.current.injectionPolicy).toBe('fail_closed');
    expect(result.current.planConfirmEnabled).toBe(true);
  });

  it('applies the stored policy in the render it becomes known, so no commit shows the defaults', async () => {
    let known: (value: boolean) => void = () => {};
    mockEnsureKeyLoaded.mockImplementation(() => new Promise<boolean>((resolve) => (known = resolve)));
    mockGet.mockImplementation(() => STORED);

    const commits: Array<{ loaded: boolean; timeout: number }> = [];
    renderHook(() => {
      const policy = useSecurityPolicy(t);
      useEffect(() => {
        commits.push({ loaded: policy.loaded, timeout: policy.timeout });
      });
      return policy;
    });
    const beforeKnown = commits.length;
    await act(async () => {
      known(true);
    });

    const afterKnown = commits.slice(beforeKnown);
    expect(afterKnown.length).toBeGreaterThan(0);
    expect(afterKnown.every((commit) => commit.loaded && commit.timeout === 123)).toBe(true);
  });

  it('keeps the stored fields an edit did not touch', async () => {
    mockGet.mockImplementation(() => STORED);
    const { result } = await setupHook();

    act(() => {
      result.current.handleAddCommandPattern('git push --force*');
    });

    expect(mockSet).toHaveBeenCalledWith(
      'securityConfig',
      expect.objectContaining({
        approvalTimeoutSeconds: 123,
        approvalTimeoutBehavior: 'allow',
        pathPolicy: { allowedRoots: ['/srv/trusted'] },
        injectionPolicy: 'fail_closed',
        planConfirmEnabled: true,
        commandDenylist: ['rm -rf /stored*', 'git push --force*'],
      }),
    );
  });

  it('starts from the defaults when nothing is stored', async () => {
    const { result } = await setupHook();

    expect(result.current.loaded).toBe(true);
    expect(result.current.timeout).toBe(120);
    expect(result.current.allowedRoots).toEqual([]);
  });

  it('stays unloaded, and saves nothing, when the manager could not read the stored policy', async () => {
    mockEnsureKeyLoaded.mockImplementation(async () => false);

    const { result } = await setupHook();

    expect(result.current.loaded).toBe(false);
    expect(mockSet).not.toHaveBeenCalled();
  });
});
