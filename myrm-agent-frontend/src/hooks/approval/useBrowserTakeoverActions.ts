/**
 * [INPUT]
 * - useBrowserTakeoverStore (POS: 浏览器 HITL takeover 请求状态)
 * - useChatStore (POS: 当前会话消息发送与流式状态)
 * - useUserControlStore (POS: 用户是否正在操作 Agent 的浏览器/桌面；managed 模式 Done/Skip 时交还)
 *
 * [OUTPUT]
 * useBrowserTakeoverActions: Complete/Skip 操作与 managed 模式交还控制权同步
 *
 * [POS]
 * 浏览器 takeover 用户操作的共享 Hook。Extension 横幅与 VNC 面板共用，避免重复逻辑。
 */

'use client';

import { useCallback } from 'react';
import { useTranslations } from 'use-intl';
import { toast } from 'sonner';
import { resolveBrowserTakeoverMessageId } from '@/store/useApprovalStore';
import useBrowserTakeoverStore, { type BrowserTakeoverUiMode } from '@/store/useBrowserTakeoverStore';
import useChatStore from '@/store/useChatStore';
import useUserControlStore from '@/store/useUserControlStore';

async function resumeVncSession(uiMode: BrowserTakeoverUiMode): Promise<{ learned: boolean } | null> {
  if (uiMode !== 'managed') {
    return null;
  }
  return useUserControlStore.getState().release();
}

export function useBrowserTakeoverActions() {
  const t = useTranslations('billing.vnc');
  const completeTakeover = useBrowserTakeoverStore((s) => s.completeTakeover);

  const handleTakeoverComplete = useCallback(async () => {
    const snapshot = {
      messageId: useBrowserTakeoverStore.getState().messageId,
      uiMode: useBrowserTakeoverStore.getState().uiMode,
      reason: useBrowserTakeoverStore.getState().reason,
      autoDetectCompletion: useBrowserTakeoverStore.getState().autoDetectCompletion,
      screenshotBase64: useBrowserTakeoverStore.getState().screenshotBase64,
      url: useBrowserTakeoverStore.getState().url,
      liveAssistUrl: useBrowserTakeoverStore.getState().liveAssistUrl,
    };
    completeTakeover();
    const resumeMessageId = resolveBrowserTakeoverMessageId(snapshot.messageId);
    console.log('[TAKEOVER_DONE] resolveMessageId:', {
      storeMessageId: snapshot.messageId,
      resolvedResumeId: resumeMessageId,
      currentSessionId: useChatStore.getState().currentSessionMessageId,
      chatId: useChatStore.getState().chatId,
    });
    if (!resumeMessageId) {
      console.error('[TAKEOVER_DONE] No resumeMessageId after all fallbacks — agent resume will not fire.', {
        storeMessageId: snapshot.messageId,
        chatId: useChatStore.getState().chatId,
      });
      toast.error(t('takeoverResumeFailed'));
      useBrowserTakeoverStore.getState().requestTakeover({
        reason: snapshot.reason,
        messageId: snapshot.messageId,
        ui_mode: snapshot.uiMode,
        auto_detect_completion: snapshot.autoDetectCompletion,
        screenshot_base64: snapshot.screenshotBase64,
        url: snapshot.url,
        live_assist_url: snapshot.liveAssistUrl,
      });
      return;
    }
    try {
      const resumeData = await resumeVncSession(snapshot.uiMode);
      console.log('[TAKEOVER_DONE] Calling sendMessage with resumeId:', resumeMessageId);
      await useChatStore.getState().sendMessage('', resumeMessageId, undefined, { action: 'completed', message: '' });
      console.log('[TAKEOVER_DONE] sendMessage completed');
      if (resumeData?.learned) {
        toast.success(t('takeoverLearned'), { duration: 3000 });
      }
    } catch (error) {
      console.error('[TAKEOVER_DONE] Resume failed:', error);
      useBrowserTakeoverStore.getState().requestTakeover({
        reason: snapshot.reason,
        messageId: snapshot.messageId,
        ui_mode: snapshot.uiMode,
        auto_detect_completion: snapshot.autoDetectCompletion,
        screenshot_base64: snapshot.screenshotBase64,
        url: snapshot.url,
        live_assist_url: snapshot.liveAssistUrl,
      });
      toast.error(t('takeoverResumeFailed'));
    }
  }, [completeTakeover, t]);

  const handleTakeoverSkip = useCallback(async () => {
    const snapshot = {
      messageId: useBrowserTakeoverStore.getState().messageId,
      uiMode: useBrowserTakeoverStore.getState().uiMode,
      reason: useBrowserTakeoverStore.getState().reason,
      autoDetectCompletion: useBrowserTakeoverStore.getState().autoDetectCompletion,
      screenshotBase64: useBrowserTakeoverStore.getState().screenshotBase64,
      url: useBrowserTakeoverStore.getState().url,
      liveAssistUrl: useBrowserTakeoverStore.getState().liveAssistUrl,
    };
    completeTakeover();
    const resumeMessageId = resolveBrowserTakeoverMessageId(snapshot.messageId);
    if (!resumeMessageId) {
      return;
    }
    try {
      await resumeVncSession(snapshot.uiMode);
      await useChatStore.getState().sendMessage('', resumeMessageId, undefined, { action: 'skipped', message: '' });
    } catch (error) {
      console.error('[TAKEOVER] Skip failed:', error);
      useBrowserTakeoverStore.getState().requestTakeover({
        reason: snapshot.reason,
        messageId: snapshot.messageId,
        ui_mode: snapshot.uiMode,
        auto_detect_completion: snapshot.autoDetectCompletion,
        screenshot_base64: snapshot.screenshotBase64,
        url: snapshot.url,
        live_assist_url: snapshot.liveAssistUrl,
      });
      toast.error(t('takeoverResumeFailed'));
    }
  }, [completeTakeover, t]);

  return { handleTakeoverComplete, handleTakeoverSkip };
}
