/**
 * FIN-01 Integration Test: Verifies the full chain from SSE event → handler → usePlanStore
 * without mocking the plan store: a turn's terminal events leave the panel's plan as the server last served it.
 * Only external deps (network, toast, notification) are mocked.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fetchWithTimeout } from '@/lib/api';
import { usePlanStore } from '@/store/chat/goals/usePlanStore';

vi.mock('@/services/notification', () => ({
  notificationService: { notify: vi.fn() },
}));

vi.mock('@/lib/utils/completionSound', () => ({
  playCompletionSound: vi.fn(() => false),
  dispatchPetSurfaceAwayCompletion: vi.fn(),
}));

vi.mock('@/services/chat', () => ({
  getChatDetail: vi.fn(async () => ({ chat: {} })),
}));

vi.mock('@/lib/utils/toast', () => ({
  toast: { error: vi.fn(), warning: vi.fn() },
}));

vi.mock('@/lib/api', () => ({
  fetchWithTimeout: vi.fn(async () => ({ ok: true, json: async () => ({ plan: null }) })),
}));

vi.mock('../handlerDeps', async () => ({
  AgentEventType: {
    GOAL_STATUS: 'goal_status',
    FILE_MUTATION_FAILED: 'file_mutation_failed',
    MESSAGE_END: 'message_end',
    ERROR: 'error',
    AGENT_CANCELLED: 'agent_cancelled',
    STEERING: 'steering',
    ITERATION_LIMIT_REACHED: 'iteration_limit_reached',
    CONTEXT_OVERFLOW_RESET: 'context_overflow_reset',
    CONTEXT_REFERENCE_WARNING: 'context_reference_warning',
    PTC_NOTIFY: 'ptc_notify',
  },
  findAssistantMessageIndex: vi.fn(() => 0),
  withRunCancelledStep: vi.fn((steps: unknown[] | undefined) => steps ?? []),
  normalizeGoalState: vi.fn(),
  getUserFriendlyError: vi.fn(async () => ({ message: 'Error', hint: undefined })),
  releaseInspectorControls: vi.fn(),
  isStreamForOpenChat: vi.fn(() => true),
  resolveStreamChatId: (state: { chatId?: string; messages?: Array<{ chatId?: string }> }) =>
    state.chatId?.trim() || state.messages?.[0]?.chatId?.trim() || '',
  useChatStore: {
    getState: vi.fn(() => ({ chatId: 'c1', setWorkspaceDir: vi.fn(), initializeChat: vi.fn() })),
  },
  useConfigStore: {
    getState: () => ({ enableCompletionSound: false, enableWebNotifications: false }),
  },
  useToolApprovalStore: {
    getState: vi.fn(() => ({ unmarkProcessing: vi.fn() })),
  },
  playCompletionSound: vi.fn(() => false),
  dispatchPetSurfaceAwayCompletion: vi.fn(),
  getContextOverflowMessage: vi.fn(() => 'overflow'),
}));

import { completionEvents } from '../completionEvents';
import { agentControlEvents } from '../agentControlEvents';
import type { StreamCtx } from '../../streamContext';

function makeActivePlan() {
  return {
    goal: 'Integration test',
    reasoning: '',
    steps: [
      { step_id: 'a', description: 'Step A', expected_output: '', status: 'in_progress' as const, dependencies: [] },
      { step_id: 'b', description: 'Step B', expected_output: '', status: 'pending' as const, dependencies: [] },
    ],
  };
}

function makeCompletedPlan() {
  return {
    goal: 'Completed task',
    reasoning: '',
    steps: [
      { step_id: 'a', description: 'Step A', expected_output: '', status: 'completed' as const, dependencies: [] },
      { step_id: 'b', description: 'Step B', expected_output: '', status: 'completed' as const, dependencies: [] },
    ],
  };
}

function makeBaseCtx(type: string, extra: Record<string, unknown> = {}): StreamCtx {
  return {
    data: { type, messageId: 'msg-1', ...extra } as never,
    input: '',
    sources: undefined,
    added: true,
    recievedMessage: 'done',
    state: {
      messages: [
        { messageId: 'msg-1', chatId: 'c1', role: 'assistant', content: '', createdAt: new Date(), progressSteps: [] },
      ],
      messageAppeared: false,
      loading: true,
    } as never,
    actions: {
      setMessages: vi.fn((updater: (s: Record<string, unknown>) => void) =>
        updater({
          messages: [
            {
              messageId: 'msg-1',
              chatId: 'c1',
              role: 'assistant',
              content: '',
              createdAt: new Date(),
              progressSteps: [],
            },
          ],
          loading: true,
          messageAppeared: false,
        }),
      ),
      setLoading: vi.fn(),
      setMessageAppeared: vi.fn(),
      _processSuggestions: vi.fn(),
      scheduleAutoSave: vi.fn(),
    } as never,
    files: [],
  };
}

describe('FIN-01 Integration: SSE event → handler → real usePlanStore', () => {
  beforeEach(() => {
    vi.mocked(fetchWithTimeout).mockClear();
    usePlanStore.setState({ plan: null, isLoading: false });
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  describe.each([
    ['MESSAGE_END', completionEvents, 'message_end', {}],
    ['ERROR', agentControlEvents, 'error', { error: 'Rate limit exceeded' }],
    ['AGENT_CANCELLED', agentControlEvents, 'agent_cancelled', { data: { reason: 'user_cancelled' } }],
  ] as const)('%s', (_name, handler, type, extra) => {
    it.each([
      ['an unfinished plan', makeActivePlan],
      ['a completed plan', makeCompletedPlan],
    ] as const)('keeps %s and asks the server for nothing (real store)', async (_label, makePlan) => {
      const plan = makePlan();
      usePlanStore.setState({ plan });

      await handler(makeBaseCtx(type, extra));
      await vi.dynamicImportSettled();

      expect(usePlanStore.getState().plan).toEqual(plan);
      expect(fetchWithTimeout).not.toHaveBeenCalled();
    });
  });

  it('STEERING does not affect plan state', async () => {
    const plan = makeActivePlan();
    usePlanStore.setState({ plan });

    const ctx = makeBaseCtx('steering', { data: { messages: ['steer'] } });
    await agentControlEvents(ctx);
    await vi.dynamicImportSettled();

    expect(usePlanStore.getState().plan).toEqual(plan);
  });
});
