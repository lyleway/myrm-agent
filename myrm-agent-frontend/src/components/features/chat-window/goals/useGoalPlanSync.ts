'use client';

import { useEffect } from 'react';
import { usePlanStore } from '@/store/chat/goals/usePlanStore';

/**
 * Keeps the plan panel on the plan the server serves for the open chat: the previous chat's plan is dropped and the new
 * one read when the chat changes, and it is read again whenever the workspace stream reconnects, because plan_update
 * signals sent while the stream was down are lost. Updates during a turn do not come through here: the stream's
 * plan_update handler makes the same store re-read (`refreshPlanForOpenChat`).
 */
export function useGoalPlanSync(chatId: string | null | undefined): void {
  const fetchPlan = usePlanStore((s) => s.fetchPlan);
  const clearPlan = usePlanStore((s) => s.clearPlan);

  useEffect(() => {
    clearPlan();
    if (!chatId) {
      return;
    }

    void fetchPlan(chatId);

    const handleReconnect = () => {
      void fetchPlan(chatId);
    };
    window.addEventListener('myrm_workspace_stream_reconnected', handleReconnect);
    return () => {
      window.removeEventListener('myrm_workspace_stream_reconnected', handleReconnect);
    };
  }, [chatId, fetchPlan, clearPlan]);
}
