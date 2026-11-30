/**
 * [INPUT]
 * - @/services/sessionWorktrees::isolateChat, classifyWorktreeError, announceWorktreesChanged (POS: gives the chat copies of its repositories)
 * - @/services/i18nToastService::showI18nToast, translateI18nKey (POS: i18n toast 封装)
 * - @/store/useChatStore, @/store/useWorkbenchStore (POS: the chat the command runs in; the drawer that shows the copies)
 *
 * [OUTPUT]
 * - executeSandboxSlashCommand: 执行 /sandbox 命令（让当前对话在仓库的独立副本里工作，并打开「副本」页签）
 *
 * [POS]
 * 把对话与用户自己的文件夹隔开的原生 Slash 命令执行服务，供 builtinActions 调用。命令只做面板里「创建独立副本」同一件事，
 * 并把面板里 IsolationNotice 会说的最要紧的一句（副本从最后一次提交开始，文件夹里没提交的文件不在副本里）也说出来，
 * 因为这条路径上用户可能不会打开面板。
 */

import { toast } from 'sonner';
import { showI18nToast, translateI18nKey } from '@/services/i18nToastService';
import type { Isolation } from '@/services/sessionWorktreeTypes';
import type { ActionResult } from '@/types/command';

export async function executeSandboxSlashCommand(): Promise<ActionResult> {
  const { default: useChatStore } = await import('@/store/useChatStore');
  const { chatId, loading } = useChatStore.getState();

  if (!chatId) {
    showI18nToast('commands.builtin.noActiveChat', undefined, { type: 'info' });
    return { success: false, error: 'No active chat' };
  }
  if (loading) {
    showI18nToast('commands.builtin.sandboxBusy', undefined, { type: 'warning' });
    return { success: false, error: 'Cannot isolate while streaming' };
  }

  const { isolateChat, classifyWorktreeError, announceWorktreesChanged } = await import('@/services/sessionWorktrees');
  const toastId = toast.loading(translateI18nKey('commands.builtin.sandboxWorking'));
  let result: Isolation;
  try {
    result = await isolateChat(chatId);
  } catch (failure) {
    toast.dismiss(toastId);
    const reason = classifyWorktreeError(failure);
    if (reason === 'chat-busy') {
      showI18nToast('commands.builtin.sandboxBusy', undefined, { type: 'warning' });
    } else if (reason === 'incognito-chat') {
      showI18nToast('commands.builtin.sandboxIncognito', undefined, { type: 'warning' });
    } else {
      showI18nToast('commands.builtin.sandboxFailed', undefined, { type: 'error' });
    }
    return { success: false, error: 'Sandbox failed' };
  }
  toast.dismiss(toastId);

  if (result.worktrees.length === 0) {
    showI18nToast('commands.builtin.sandboxNothing', undefined, { type: 'info' });
    return { success: true, newInputValue: '' };
  }

  const uncommitted = Object.values(result.uncommittedInSource).reduce((total, count) => total + count, 0);
  const made = result.created.length;
  showI18nToast(
    made > 0 ? 'commands.builtin.sandboxCreated' : 'commands.builtin.sandboxAlready',
    { count: made > 0 ? made : result.worktrees.length },
    {
      type: 'success',
      ...(uncommitted > 0
        ? { descriptionKey: 'commands.builtin.sandboxUncommitted', descriptionValues: { count: uncommitted } }
        : {}),
    },
  );

  announceWorktreesChanged(chatId);
  const { useWorkbenchStore } = await import('@/store/useWorkbenchStore');
  useWorkbenchStore.getState().setActiveTab('worktrees');
  useWorkbenchStore.getState().setOpen(true);
  return { success: true, newInputValue: '' };
}
