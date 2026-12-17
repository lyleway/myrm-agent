/**
 * [INPUT]
 * - @/store/useChatStore (POS: 活跃聊天、流式状态与目标模式开关)
 * - @/lib/api::fetchWithTimeout (POS: 目标状态查询)
 * - @/store/chat/goals/goalActionClient::postGoalAction (POS: 目标暂停 / 恢复 / 取消请求，点名目标并返回服务端回执)
 * - @/store/chat/goals/useGoalStore (POS: 回执里的状态落到当前聊天的目标卡)
 * - @/services/i18nToastService::showI18nToast (POS: i18n toast 封装)
 *
 * [OUTPUT]
 * - executeGoalSlashCommand: 执行 /goal 命令（设置目标，或 status / pause / resume / clear 子命令）
 *
 * [POS]
 * 原生 /goal Slash 命令执行服务。供 builtinActions 调用。
 */

import { showI18nToast } from '@/services/i18nToastService';
import type { ActionResult } from '@/types/command';

/** The notice for each way a goal control did not take effect (a held note has been explained already). */
const FAILURE_TOAST_KEYS = {
  busy: 'commands.builtin.goalActionBusy',
  stale: 'commands.builtin.goalActionStale',
  unconfirmed: 'commands.builtin.goalActionUnconfirmed',
  failed: 'commands.builtin.goalActionFailed',
} as const;

export async function executeGoalSlashCommand(inputValue: string): Promise<ActionResult> {
  const { default: useChatStore } = await import('@/store/useChatStore');
  const { fetchWithTimeout } = await import('@/lib/api');
  const { chatId, loading, setIsGoalMode, setInputMessage } = useChatStore.getState();

  if (!chatId) {
    showI18nToast('commands.builtin.noActiveChat', undefined, { type: 'info' });
    return { success: false, error: 'No active chat' };
  }

  const args = inputValue.replace(/^\/goal\s*/i, '').trim();
  if (!args) {
    showI18nToast('commands.builtin.goalUsage', undefined, { type: 'info' });
    return { success: false, error: 'Missing goal arguments' };
  }

  const firstToken = args.split(/\s+/)[0]?.toLowerCase() ?? '';
  const goalSubcommands = new Set(['status', 'pause', 'resume', 'clear', 'cancel']);

  /** The chat's current goal as the server has it now; null when the chat has none. */
  const readCurrentGoal = async (): Promise<{ goal_id?: string; status?: string } | null> => {
    const res = await fetchWithTimeout(`/goals/${chatId}/status`);
    if (!res.ok) {
      throw new Error(`Goal status failed with HTTP ${res.status}`);
    }
    const data = (await res.json()) as { goal?: { goal_id?: string; status?: string } | null };
    return data.goal ?? null;
  };

  /**
   * Sends a goal control for the goal the chat has right now. The server tells a goal that moved on, a goal still
   * finishing its last step and an answer that never came apart from "command failed", and each gets its own notice.
   */
  const controlGoal = async (action: 'pause' | 'resume' | 'cancel', doneKey: string): Promise<ActionResult> => {
    const goal = await readCurrentGoal();
    if (!goal?.goal_id) {
      showI18nToast('commands.builtin.goalNoActive', undefined, { type: 'info' });
      return { success: false, error: 'No active goal' };
    }
    const [{ postGoalAction }, { needsReread }, { useGoalStore }] = await Promise.all([
      import('@/store/chat/goals/goalActionClient'),
      import('@/store/chat/goals/goalWriteOutcome'),
      import('@/store/chat/goals/useGoalStore'),
    ]);
    const result = await postGoalAction(chatId, goal.goal_id, action);
    if (result.outcome === 'done') {
      useGoalStore.getState().updateGoalStatus(chatId, result.goalId, result.status);
      showI18nToast(doneKey, undefined, { type: 'success' });
      return { success: true, newInputValue: '' };
    }
    if (needsReread(result.outcome)) {
      void useGoalStore.getState().refreshActiveGoal(chatId);
    }
    if (result.outcome !== 'held') {
      showI18nToast(FAILURE_TOAST_KEYS[result.outcome], undefined, { type: 'error' });
    }
    return { success: false, error: 'Goal command failed' };
  };

  try {
    if (goalSubcommands.has(firstToken)) {
      if (firstToken === 'status') {
        const goal = await readCurrentGoal();
        if (!goal?.status) {
          showI18nToast('commands.builtin.goalNoActive', undefined, { type: 'info' });
        } else {
          showI18nToast('commands.builtin.goalStatus', { status: goal.status }, { type: 'info' });
        }
        return { success: true, newInputValue: '' };
      }
      if (firstToken === 'pause') {
        return await controlGoal('pause', 'commands.builtin.goalPaused');
      }
      if (firstToken === 'resume') {
        return await controlGoal('resume', 'commands.builtin.goalResumed');
      }
      if (firstToken === 'clear' || firstToken === 'cancel') {
        return await controlGoal('cancel', 'commands.builtin.goalCleared');
      }
    }

    if (loading) {
      showI18nToast('chat.fork.streamingBlocked', undefined, { type: 'warning' });
      return { success: false, error: 'Cannot set goal while streaming' };
    }

    setIsGoalMode(true);
    setInputMessage(args);
    showI18nToast('commands.builtin.goalSet', undefined, { type: 'info' });
    return { success: true, newInputValue: '' };
  } catch {
    showI18nToast('commands.builtin.goalActionFailed', undefined, { type: 'error' });
    return { success: false, error: 'Goal command failed' };
  }
}
