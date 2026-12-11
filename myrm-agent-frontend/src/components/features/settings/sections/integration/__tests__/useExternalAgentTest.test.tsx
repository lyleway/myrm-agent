/** @vitest-environment jsdom */
import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { DEFAULT_AGENT, newEnvRow, toDraft, type ExternalAgentDraft } from '../externalAgentModel';

const mocks = vi.hoisted(() => ({
  apiRequest: vi.fn(),
  toast: { success: vi.fn(), error: vi.fn() },
  // Every key is known except the reason codes a test names as unknown.
  unknownReasons: new Set<string>(),
}));

const translate = Object.assign((key: string) => key, {
  has: (key: string) => !mocks.unknownReasons.has(key),
});

vi.mock('next-intl', () => ({ useTranslations: () => translate }));
vi.mock('sonner', () => ({ toast: mocks.toast }));
vi.mock('@/lib/api', () => ({ apiRequest: mocks.apiRequest }));

import { useExternalAgentTest } from '../useExternalAgentTest';

const CHECK_URL = '/channels/manage/external-agents/test';

const kimi = (overrides: Partial<ExternalAgentDraft> = {}): ExternalAgentDraft => ({
  ...toDraft({ ...DEFAULT_AGENT, name: 'kimi-code', command: ' kimi ', type: 'acp' }),
  ...overrides,
});

const sentBody = (): Record<string, unknown> => JSON.parse(mocks.apiRequest.mock.calls[0][1].body as string);

describe('useExternalAgentTest', () => {
  beforeEach(() => {
    mocks.apiRequest.mockReset();
    mocks.toast.success.mockClear();
    mocks.toast.error.mockClear();
    mocks.unknownReasons.clear();
  });

  it('checks the entry as it would be stored, unsaved changes and environment included', async () => {
    mocks.apiRequest.mockResolvedValue({ ok: true, message: 'ready', agentVersion: '2.9.1' });
    const draft = kimi({ envRows: [newEnvRow('MY_FLAG', '1')] });
    const { result } = renderHook(() => useExternalAgentTest(draft, [], true));

    await act(() => result.current.runTest());

    expect(mocks.apiRequest).toHaveBeenCalledWith(CHECK_URL, expect.objectContaining({ method: 'POST' }));
    expect(sentBody()).toMatchObject({
      name: 'kimi-code',
      command: 'kimi',
      type: 'acp',
      permissionMode: 'safe',
      authMode: 'subscription',
      env: { MY_FLAG: '1' },
    });
    expect(mocks.toast.success).toHaveBeenCalledWith('testReadyVersion');
  });

  it('says why a refused agent is not ready, with the sign-in command it declares', async () => {
    mocks.apiRequest.mockResolvedValue({
      ok: false,
      message: 'The agent needs its login',
      reason: 'NOT_LOGGED_IN',
      loginCommand: 'kimi acp --login',
    });
    const { result } = renderHook(() => useExternalAgentTest(kimi(), [], true));

    await act(() => result.current.runTest());

    expect(mocks.toast.error).toHaveBeenCalledWith('testReasons.NOT_LOGGED_IN', { description: 'testSignInHint' });
  });

  it('falls back to the server message for a reason the page has no words for', async () => {
    mocks.unknownReasons.add('testReasons.SOMETHING_NEW');
    mocks.apiRequest.mockResolvedValue({ ok: false, message: 'Something new went wrong', reason: 'SOMETHING_NEW' });
    const { result } = renderHook(() => useExternalAgentTest(kimi(), [], true));

    await act(() => result.current.runTest());

    expect(mocks.toast.error).toHaveBeenCalledWith('Something new went wrong');
  });

  it('refuses to check an entry without a name, without asking the server', async () => {
    const { result } = renderHook(() => useExternalAgentTest(kimi({ name: '  ' }), [], true));

    await act(() => result.current.runTest());

    expect(mocks.toast.error).toHaveBeenCalledWith('nameRequired');
    expect(mocks.apiRequest).not.toHaveBeenCalled();
  });

  it('refuses to check an entry whose environment has a line that cannot be saved', async () => {
    const { result } = renderHook(() => useExternalAgentTest(kimi({ envRows: [newEnvRow('1BAD', 'x')] }), [], true));

    await act(() => result.current.runTest());

    expect(mocks.toast.error).toHaveBeenCalledWith('envFixBeforeSave');
    expect(mocks.apiRequest).not.toHaveBeenCalled();
  });

  it('says the check failed when the server cannot be reached, and is no longer testing', async () => {
    mocks.apiRequest.mockRejectedValue(new Error('offline'));
    const { result } = renderHook(() => useExternalAgentTest(kimi(), [], true));

    await act(() => result.current.runTest());

    expect(mocks.toast.error).toHaveBeenCalledWith('testFailed');
    expect(result.current.isTesting).toBe(false);
  });
});
