// @vitest-environment jsdom
/**
 * The card offers background notifications only while the browser has not granted them.
 *
 * Real scenario: a user expands the goal card, taps "enable background notification" and answers the browser prompt.
 * The browser owns the answer, so the card must follow it: the offer goes away after a grant, stays after a refusal,
 * and reappears if the permission is withdrawn in the browser settings.
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { fetchMock, chatState, sonnerToast, stableT, notifier } = vi.hoisted(() => ({
  stableT: (key: string) => key,
  fetchMock: vi.fn(),
  chatState: { chatId: 'chat-1' },
  sonnerToast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }),
  notifier: {
    isSupported: true,
    permission: 'default' as NotificationPermission,
    requestPermission: vi.fn<() => Promise<NotificationPermission>>(),
  },
}));

vi.mock('next-intl', () => ({ useTranslations: () => stableT }));
vi.mock('sonner', () => ({ toast: sonnerToast }));
vi.mock('@/lib/api', () => ({ fetchWithTimeout: fetchMock }));
vi.mock('@/components/features/checkpoint/TaskAirbagCapsule', () => ({ TaskAirbagCapsule: () => null }));
vi.mock('@/services/notification', () => ({ notificationService: notifier }));
vi.mock('@/store/useChatStore', () => ({
  default: Object.assign((selector: (state: typeof chatState) => unknown) => selector(chatState), {
    getState: () => chatState,
  }),
}));

import { useGoalStore } from '@/store/chat/goals/useGoalStore';
import { normalizeGoalState } from '@/store/chat/messageStream/streamHelpers';
import { GoalStatusCard } from '../GoalStatusCard';

const GOAL = { goal_id: 'g1', objective: 'Ship it', status: 'active' as const, tokens_used: 0, time_used_seconds: 0 };

const OFFER = 'enableBackgroundNotification';

async function openCard(): Promise<void> {
  fetchMock.mockResolvedValue(new Response(JSON.stringify({ goal: GOAL }), { status: 200 }));
  useGoalStore.setState({ chatId: chatState.chatId, activeGoal: normalizeGoalState(GOAL) });
  render(<GoalStatusCard />);
  fireEvent.click(await screen.findByTestId('goal-status-header'));
}

describe('GoalStatusCard background notification offer', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    chatState.chatId = 'chat-1';
    notifier.isSupported = true;
    notifier.permission = 'default';
  });

  it('stops offering once the browser grants the permission', async () => {
    notifier.requestPermission.mockImplementation(async () => {
      notifier.permission = 'granted';
      return 'granted';
    });
    await openCard();

    fireEvent.click(await screen.findByRole('button', { name: OFFER }));

    await waitFor(() => expect(sonnerToast.success).toHaveBeenCalledWith('notificationEnabled'));
    expect(screen.queryByRole('button', { name: OFFER })).toBeNull();
  });

  it('keeps offering after the user refuses the prompt', async () => {
    notifier.requestPermission.mockImplementation(async () => {
      notifier.permission = 'denied';
      return 'denied';
    });
    await openCard();

    fireEvent.click(await screen.findByRole('button', { name: OFFER }));

    await waitFor(() => expect(sonnerToast.error).toHaveBeenCalledWith('notificationDenied'));
    expect(screen.getByRole('button', { name: OFFER })).toBeInTheDocument();
  });

  it('does not offer a permission the browser has already granted', async () => {
    notifier.permission = 'granted';
    await openCard();

    expect(await screen.findByTestId('goal-status-header')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: OFFER })).toBeNull();
  });

  it('does not offer notifications in a browser without them', async () => {
    notifier.isSupported = false;
    await openCard();

    expect(await screen.findByTestId('goal-status-header')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: OFFER })).toBeNull();
  });

  it('offers again when the permission was withdrawn in the browser settings', async () => {
    notifier.permission = 'granted';
    await openCard();
    expect(screen.queryByRole('button', { name: OFFER })).toBeNull();

    notifier.permission = 'default';
    const header = screen.getByTestId('goal-status-header');
    fireEvent.click(header);
    fireEvent.click(header);

    expect(await screen.findByRole('button', { name: OFFER })).toBeInTheDocument();
  });
});
