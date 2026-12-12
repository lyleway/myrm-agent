'use client';

import { useState } from 'react';
import type { useTranslations } from 'next-intl';
import { toast } from 'sonner';
import { Button } from '@/components/primitives/button';
import { useGoalStore } from '@/store/chat/goals/useGoalStore';
import { AlertIcon } from './goal-icons';
import type { GoalAction } from './goalStatusTypes';

/** What "add tokens and resume" adds; the button's label names the same amount. */
const BUDGET_TOP_UP_TOKENS = 10_000;

interface GoalBudgetLimitedActionProps {
  chatId: string;
  /** The goal the card shows: the top-up is for it, and is refused if the goal has moved on since. */
  goalId: string;
  onAction: (action: GoalAction) => Promise<boolean>;
  t: ReturnType<typeof useTranslations>;
}

export function GoalBudgetLimitedAction({ chatId, goalId, onAction, t }: GoalBudgetLimitedActionProps) {
  // One top-up at a time: the button waits while the request is out, so a second click cannot add the tokens twice.
  const [isPending, setIsPending] = useState(false);

  const addTokensAndResume = async () => {
    setIsPending(true);
    try {
      const { outcome } = await useGoalStore.getState().updateGoalBudget(chatId, goalId, BUDGET_TOP_UP_TOKENS);
      if (outcome === 'done') {
        await onAction('resume');
      } else if (outcome === 'stale') {
        toast.error(t('goalActionStale'));
      } else if (outcome === 'unconfirmed') {
        toast.error(t('goalActionUnconfirmed'));
      } else if (outcome === 'failed') {
        toast.error(t('budgetUpdateFailed'));
      }
    } finally {
      setIsPending(false);
    }
  };

  return (
    <div className="mt-4 p-3 bg-red-500/10 border border-red-500/20 rounded-lg">
      <div className="flex items-center gap-2 mb-2">
        <AlertIcon className="h-4 w-4 text-red-600" />
        <p className="text-sm text-red-600 font-medium">{t('budgetExhaustedMessage')}</p>
      </div>
      <div className="flex gap-2 items-center">
        <Button
          size="sm"
          variant="outline"
          className="w-full border-red-200 hover:bg-red-50"
          disabled={isPending}
          onClick={(e) => {
            e.stopPropagation();
            void addTokensAndResume();
          }}
        >
          {t('addTokensAndResume')}
        </Button>
      </div>
    </div>
  );
}
