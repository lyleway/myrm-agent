import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { MobileApiError } from '@/lib/mobileRemote';
import { listChatPendingApprovals, type ChatPendingApprovals } from '@/services/approvals';
import useApprovalStore, { type ApprovalPayload } from '@/store/useApprovalStore';

import { useMobileChatApprovals } from '../useMobileChatApprovals';

vi.mock('@/services/approvals', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/approvals')>()),
  listChatPendingApprovals: vi.fn(),
}));

const list = vi.mocked(listChatPendingApprovals);
const POLL_INTERVAL_MS = 10_000;

const approval = (approvalId: string, chatId = 'chat-1'): ApprovalPayload => ({
  approval_id: approvalId,
  user_id: 'user-1',
  action_type: 'external_agent_permission',
  status: 'PENDING',
  severity: 'high',
  chat_id: chatId,
});

const answer = (approvals: ApprovalPayload[], desktopOnly = 0): ChatPendingApprovals => ({ approvals, desktopOnly });

const queuedIds = (): string[] => useApprovalStore.getState().queue.map((item) => item.approval_id);

function setVisibility(state: DocumentVisibilityState): void {
  Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => state });
}

/** Lets the pending answer of the last pull reach the drawer. */
const settle = () =>
  act(async () => {
    await vi.advanceTimersByTimeAsync(0);
  });

const tick = (ms: number) =>
  act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });

beforeEach(() => {
  vi.useFakeTimers();
  setVisibility('visible');
  list.mockReset();
  list.mockResolvedValue(answer([]));
  useApprovalStore.setState({ isOpen: false, queue: [] });
});

afterEach(() => {
  vi.useRealTimers();
  setVisibility('visible');
});

describe('useMobileChatApprovals polling', () => {
  it('asks for the chat at once, then every ten seconds while the phone is shown', async () => {
    renderHook(() => useMobileChatApprovals('chat-1'));
    expect(list).toHaveBeenCalledExactlyOnceWith('chat-1');

    await tick(POLL_INTERVAL_MS);

    expect(list).toHaveBeenCalledTimes(2);
    expect(list).toHaveBeenLastCalledWith('chat-1');
  });

  it('stays quiet while the phone is hidden, and asks again as soon as it is shown', async () => {
    renderHook(() => useMobileChatApprovals('chat-1'));
    setVisibility('hidden');

    await tick(POLL_INTERVAL_MS * 3);
    expect(list).toHaveBeenCalledTimes(1);

    setVisibility('visible');
    await act(async () => {
      document.dispatchEvent(new Event('visibilitychange'));
    });
    expect(list).toHaveBeenCalledTimes(2);
  });

  it('stops asking once unmounted', async () => {
    const { unmount } = renderHook(() => useMobileChatApprovals('chat-1'));

    unmount();
    await tick(POLL_INTERVAL_MS * 3);

    expect(list).toHaveBeenCalledTimes(1);
  });

  it('does not stack a pull behind one still in flight', async () => {
    let finish!: (value: ChatPendingApprovals) => void;
    list.mockReturnValueOnce(
      new Promise<ChatPendingApprovals>((resolve) => {
        finish = resolve;
      }),
    );
    renderHook(() => useMobileChatApprovals('chat-1'));

    await tick(POLL_INTERVAL_MS * 2);
    expect(list).toHaveBeenCalledTimes(1);

    await act(async () => {
      finish(answer([]));
    });
    await tick(POLL_INTERVAL_MS);
    expect(list).toHaveBeenCalledTimes(2);
  });
});

describe('useMobileChatApprovals drawer sync', () => {
  it('opens the requests the chat waits on, and reports how many wait for the computer', async () => {
    list.mockResolvedValue(answer([approval('ap-1'), approval('ap-2')], 3));

    const { result } = renderHook(() => useMobileChatApprovals('chat-1'));
    await settle();

    expect(queuedIds()).toEqual(['ap-1', 'ap-2']);
    expect(useApprovalStore.getState().isOpen).toBe(true);
    expect(result.current).toEqual({
      desktopOnly: 3,
      sessionEnded: false,
      waitingWhileHidden: 0,
      reopenDrawer: expect.any(Function),
    });
  });

  it('counts the phone-decidable requests of this chat that a hidden drawer keeps out of sight, and reopens it', () => {
    // A hidden phone keeps the sync quiet, so the queue is exactly what the test sets.
    setVisibility('hidden');
    useApprovalStore.setState({
      isOpen: false,
      queue: [
        approval('ap-1'),
        approval('ap-other-chat', 'chat-2'),
        { ...approval('ap-dom'), action_type: 'high_risk_dom_action' },
      ],
    });

    const { result } = renderHook(() => useMobileChatApprovals('chat-1'));
    expect(result.current.waitingWhileHidden).toBe(1);

    act(() => result.current.reopenDrawer());
    expect(useApprovalStore.getState().isOpen).toBe(true);
    expect(result.current.waitingWhileHidden).toBe(0);
  });

  it('does not queue a request the drawer already holds', async () => {
    useApprovalStore.getState().openApproval(approval('ap-1'));
    list.mockResolvedValue(answer([approval('ap-1')]));

    renderHook(() => useMobileChatApprovals('chat-1'));
    await settle();

    expect(queuedIds()).toEqual(['ap-1']);
  });

  it('closes a card of this chat that the list no longer carries, and keeps the cards of other chats', async () => {
    useApprovalStore.getState().openApproval(approval('ap-decided-on-computer', 'chat-1'));
    useApprovalStore.getState().openApproval(approval('ap-other-chat', 'chat-2'));

    renderHook(() => useMobileChatApprovals('chat-1'));
    await settle();

    expect(queuedIds()).toEqual(['ap-other-chat']);
  });

  it('does not reopen a request decided while its list was on the way', async () => {
    let answerLate!: (value: ChatPendingApprovals) => void;
    list.mockResolvedValueOnce(answer([approval('ap-1')]));
    list.mockReturnValueOnce(
      new Promise<ChatPendingApprovals>((resolve) => {
        answerLate = resolve;
      }),
    );
    renderHook(() => useMobileChatApprovals('chat-1'));
    await settle();
    await tick(POLL_INTERVAL_MS);
    expect(list).toHaveBeenCalledTimes(2);

    act(() => useApprovalStore.getState().closeApproval('ap-1'));
    await act(async () => {
      answerLate(answer([approval('ap-1')]));
    });

    expect(queuedIds()).toEqual([]);
  });

  it('keeps a drawer the person hid shut when a card of this chat settles elsewhere', async () => {
    useApprovalStore.getState().openApproval(approval('ap-decided-on-computer'));
    useApprovalStore.getState().openApproval(approval('ap-still-waiting'));
    useApprovalStore.setState({ isOpen: false });
    list.mockResolvedValue(answer([approval('ap-still-waiting')]));

    renderHook(() => useMobileChatApprovals('chat-1'));
    await settle();

    expect(queuedIds()).toEqual(['ap-still-waiting']);
    expect(useApprovalStore.getState().isOpen).toBe(false);
  });

  it('reports a session the desktop no longer accepts, and clears it on the next answer', async () => {
    list.mockRejectedValueOnce(new MobileApiError(401));

    const { result } = renderHook(() => useMobileChatApprovals('chat-1'));
    await settle();
    expect(result.current.sessionEnded).toBe(true);

    await tick(POLL_INTERVAL_MS);
    expect(result.current.sessionEnded).toBe(false);
  });

  it('keeps polling and reports nothing on any other failure', async () => {
    list.mockRejectedValueOnce(new Error('network down'));

    const { result } = renderHook(() => useMobileChatApprovals('chat-1'));
    await settle();
    expect(result.current.sessionEnded).toBe(false);

    await tick(POLL_INTERVAL_MS);
    expect(list).toHaveBeenCalledTimes(2);
  });

  it('drops an answer that arrives after the phone moved to another chat', async () => {
    let finishOld!: (value: ChatPendingApprovals) => void;
    list.mockReturnValueOnce(
      new Promise<ChatPendingApprovals>((resolve) => {
        finishOld = resolve;
      }),
    );
    list.mockResolvedValueOnce(answer([approval('ap-new', 'chat-2')]));

    const { result, rerender } = renderHook(({ chatId }) => useMobileChatApprovals(chatId), {
      initialProps: { chatId: 'chat-1' },
    });
    rerender({ chatId: 'chat-2' });
    await settle();
    expect(list).toHaveBeenLastCalledWith('chat-2');

    await act(async () => {
      finishOld(answer([approval('ap-old', 'chat-1')], 5));
    });

    expect(queuedIds()).toEqual(['ap-new']);
    expect(result.current.desktopOnly).toBe(0);
  });
});
