'use client';

import { useCallback, useRef, useState } from 'react';
import { useTranslations } from 'next-intl';
import { toast } from 'sonner';
import { postGoalAction } from '@/store/chat/goals/goalActionClient';
import { needsReread } from '@/store/chat/goals/goalWriteOutcome';
import { useGoalStore } from '@/store/chat/goals/useGoalStore';
import type { GoalAction } from './goalStatusTypes';

/**
 * Sends the goal controls for the goal the card shows, one at a time per chat: a press that arrives while another
 * control of that chat is still out is ignored, so a double click neither repeats the request nor shows its toast
 * twice. A control that is out for one chat does not hold the controls of another.
 *
 * The control names `goalId`, so a card that is behind (the goal was replaced or moved on) is told so and reads the goal
 * again instead of acting on another goal. On success the store takes the status the server reports, not the one the
 * control was expected to lead to.
 *
 * `run` resolves whether the server took the action; a held note, a refusal, a failure or an answer that never came
 * leaves the goal as it was on screen. `pendingAction` is the control of the current chat that is out, for the buttons
 * to wait on.
 */
export function useGoalAction(chatId: string | null | undefined, goalId: string | null | undefined) {
  const t = useTranslations('Goal');
  const [pendingByChat, setPendingByChat] = useState<Readonly<Record<string, GoalAction>>>({});
  const outChatIds = useRef(new Set<string>());

  const run = useCallback(
    async (action: GoalAction, note?: string): Promise<boolean> => {
      if (!chatId || !goalId || outChatIds.current.has(chatId)) {
        return false;
      }
      outChatIds.current.add(chatId);
      setPendingByChat((current) => ({ ...current, [chatId]: action }));
      try {
        const result = await postGoalAction(chatId, goalId, action, note);
        if (result.outcome === 'done') {
          toast.success(t(`goalActionSuccess_${action}` as 'goalActionSuccess_pause'));
          // Only a pause note is a status reason; the note of a rejected review is the agent's next message.
          const reason = action === 'pause' ? note?.trim() || undefined : undefined;
          // A chat opened while the request was out is not this chat: the store drops a status that is no longer its own.
          useGoalStore.getState().updateGoalStatus(chatId, result.goalId, result.status, reason);
          return true;
        }
        if (result.outcome === 'busy') {
          toast.error(t('goalActionBusy'));
        } else if (result.outcome === 'stale') {
          toast.error(t('goalActionStale'));
        } else if (result.outcome === 'unconfirmed') {
          toast.error(t('goalActionUnconfirmed'));
        } else if (result.outcome === 'failed') {
          toast.error(t(`goalActionFailed_${action}` as 'goalActionFailed_pause'));
        }
        if (needsReread(result.outcome)) {
          void useGoalStore.getState().refreshActiveGoal(chatId);
        }
        return false;
      } finally {
        outChatIds.current.delete(chatId);
        setPendingByChat((current) => Object.fromEntries(Object.entries(current).filter(([id]) => id !== chatId)));
      }
    },
    [chatId, goalId, t],
  );

  return { run, pendingAction: (chatId ? pendingByChat[chatId] : undefined) ?? null };
}
