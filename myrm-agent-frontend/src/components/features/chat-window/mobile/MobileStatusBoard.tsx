'use client';

/**
 * Mobile Command Center - real-time task monitoring, approval, and control.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import { ArrowLeft, Square, Activity, MessageCircleQuestion } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { useShallow } from 'zustand/react/shallow';

import { isLocalDevHost } from '@/components/dev/localDevHost';
import { scheduleMobilePairRefresh } from '@/lib/mobileRemote';
import { toast } from '@/lib/utils/toast';
import { useE2EEStatus } from '@/lib/e2ee/useE2EEStatus';
import E2EESecurityPanel from '@/components/features/e2ee/E2EESecurityPanel';
import { Button } from '@/components/primitives/button';
import { partitionApprovalQueue } from '@/lib/approval/visualApprovalSurface';
import { useToolApprovalResolve } from '@/hooks/approval/useToolApprovalResolve';
import { useVisualApprovalSnapshot } from '@/hooks/approval/useVisualApprovalSnapshot';
import { useMobileChatApprovals } from '@/hooks/approval/useMobileChatApprovals';
import useBrowserInspectorStore, { selectScopedBrowserViewData } from '@/store/useBrowserInspectorStore';
import useChatStore from '@/store/useChatStore';
import useDesktopInspectorStore, { selectScopedDesktopViewData } from '@/store/useDesktopInspectorStore';
import useToolApprovalStore from '@/store/useToolApprovalStore';
import { useGoalPlanSync } from '@/components/features/chat-window/goals/useGoalPlanSync';
import { useGoalSync } from '@/components/features/chat-window/goals/useGoalSync';
import { usePlanStore } from '@/store/chat/goals/usePlanStore';
import { useGoalStore } from '@/store/chat/goals/useGoalStore';
import { useTurnStoppable } from '@/hooks/chat/useTurnStoppable';
import { MobileApprovalsNotice } from './MobileApprovalsNotice';
import { MobileStatusApprovalsSection } from './MobileStatusApprovalsSection';
import { MobileStatusMessageBody } from './MobileStatusMessageBody';
import { MobilePushDiscoveryBanner } from './MobilePushDiscoveryBanner';
import { MobileQuickCommandComposer } from './MobileQuickCommandComposer';
import RunStatusChip from '@/components/features/copilot/RunStatusChip';
import SessionAdvisorPanel from '@/components/features/copilot/SessionAdvisorPanel';

export default function MobileStatusBoard({ chatId }: { chatId: string }) {
  const router = useRouter();
  const t = useTranslations('agent.mobileCommand');
  const tAgent = useTranslations('agent');

  const { messages, loading, stopMessage, isMessagesLoaded, sendMessage, steerMessage } = useChatStore(
    useShallow((state) => ({
      messages: state.messages,
      loading: state.loading,
      stopMessage: state.stopMessage,
      isMessagesLoaded: state.isMessagesLoaded,
      sendMessage: state.sendMessage,
      steerMessage: state.steerMessage,
    })),
  );

  const turnStoppable = useTurnStoppable();
  const approvalQueue = useToolApprovalStore((s) => s.queue);
  const desktopViewData = useDesktopInspectorStore((state) => selectScopedDesktopViewData(state.viewData, chatId));
  const browserViewData = useBrowserInspectorStore((state) => selectScopedBrowserViewData(state.viewData, chatId));
  const desktopLoading = useDesktopInspectorStore((state) => state.isSnapshotLoading);
  const browserLoading = useBrowserInspectorStore((state) => state.isSnapshotLoading);
  const { resolveRequest, approveAll, rejectAll, isLoading: isApprovalLoading } = useToolApprovalResolve();
  const [previewCollapsed, setPreviewCollapsed] = useState(false);
  const [lightboxSrc, setLightboxSrc] = useState<string | null>(null);
  const [previewTab, setPreviewTab] = useState<'browser' | 'desktop'>('browser');
  const [advisorOpen, setAdvisorOpen] = useState(false);
  const [advisorQuestion, setAdvisorQuestion] = useState('');
  const e2ee = useE2EEStatus();
  const { plan } = usePlanStore();
  const activeGoal = useGoalStore((s) => s.activeGoal);

  useGoalPlanSync(chatId);
  useGoalSync(chatId);

  const chatApprovalQueue = useMemo(
    () => approvalQueue.filter((request) => request.chatId === chatId),
    [approvalQueue, chatId],
  );

  const { inlineRequests, modalRequests } = useMemo(
    () => partitionApprovalQueue(chatApprovalQueue),
    [chatApprovalQueue],
  );

  const { status, snapshotFetchFailed, retrySnapshot } = useVisualApprovalSnapshot(inlineRequests);
  const snapshotRetrying = status === 'loading';
  const chatApprovalSync = useMobileChatApprovals(chatId);

  const autoStartFired = useRef(false);

  useEffect(() => {
    void useChatStore.getState().loadMessages(chatId);
  }, [chatId]);

  useEffect(() => scheduleMobilePairRefresh(), []);

  useEffect(() => {
    const handler = (event: Event) => {
      const detail = (event as CustomEvent<{ question?: string }>).detail;
      setAdvisorQuestion(detail?.question ?? '');
      setAdvisorOpen(true);
    };
    window.addEventListener('copilot-open-advisor', handler);
    return () => window.removeEventListener('copilot-open-advisor', handler);
  }, []);

  useEffect(() => {
    // The production literal lets a build drop this E2E hook; isLocalDevHost keeps it to loopback hosts.
    if (process.env.NODE_ENV === 'production' || !isLocalDevHost()) {
      return;
    }
    window.__MYRM_E2E_MOBILE_CC__ = {
      setLoading: (loading: boolean) => {
        useChatStore.setState({ loading });
      },
    };
    return () => {
      delete window.__MYRM_E2E_MOBILE_CC__;
    };
  }, []);

  useEffect(() => {
    if (!isMessagesLoaded || loading || autoStartFired.current) {
      return;
    }
    const pendingMessage = sessionStorage.getItem('myrm_mobile_autostart_message');
    if (!pendingMessage) {
      return;
    }
    autoStartFired.current = true;
    sessionStorage.removeItem('myrm_mobile_autostart_message');
    sendMessage(pendingMessage);
  }, [isMessagesLoaded, loading, sendMessage]);

  useEffect(() => {
    if (!lightboxSrc) {
      return;
    }
    document.body.style.overflow = 'hidden';
    const handler = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setLightboxSrc(null);
      }
    };
    window.addEventListener('keydown', handler);
    return () => {
      document.body.style.overflow = '';
      window.removeEventListener('keydown', handler);
    };
  }, [lightboxSrc]);

  const handleSubmitCommand = useCallback(
    async (text: string): Promise<boolean> => {
      let accepted = false;
      try {
        accepted = await (loading ? steerMessage(text) : sendMessage(text));
      } catch (error) {
        // sendMessage rejects while the server still runs another turn; to the user that is a refused command too.
        console.warn('Mobile command was not accepted:', error);
      }
      if (!accepted) {
        toast.error(t('commandNotAccepted'));
      }
      return accepted;
    },
    [loading, sendMessage, steerMessage, t],
  );

  const handleOpenAdvisor = useCallback((question: string) => {
    setAdvisorQuestion(question);
    setAdvisorOpen(true);
  }, []);

  const handleOpenFullConversation = useCallback(() => {
    router.push(`/${chatId}`);
  }, [router, chatId]);

  if (!isMessagesLoaded) {
    return (
      <div className="flex h-[100dvh] items-center justify-center bg-background">
        <div className="flex flex-col items-center gap-4">
          <Activity className="h-8 w-8 animate-pulse text-primary" />
          <span className="text-sm text-muted-foreground">{tAgent('loading')}</span>
        </div>
      </div>
    );
  }

  const lastAssistantMessage = [...messages].reverse().find((m) => m.role === 'assistant');
  const pendingCount = chatApprovalQueue.length;

  return (
    <div className="flex flex-col h-[100dvh] bg-background/50 backdrop-blur-3xl">
      <div className="flex items-center p-4 border-b bg-background/80 sticky top-0 z-50">
        <Button variant="ghost" size="icon" onClick={() => router.back()} className="shrink-0">
          <ArrowLeft className="h-5 w-5" />
        </Button>
        <div className="ml-3 flex min-w-0 flex-col">
          <h1 className="text-base font-semibold leading-tight">{t('title')}</h1>
          <span className="text-xs text-muted-foreground">{loading ? t('running') : t('finished')}</span>
          <Button
            type="button"
            variant="link"
            className="h-auto justify-start p-0 text-xs font-normal text-primary"
            data-testid="mobile-command-view-full-conversation"
            onClick={handleOpenFullConversation}
          >
            {t('viewFull')} &rarr;
          </Button>
        </div>
        <div className="ml-auto flex items-center gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="h-8 gap-1 px-2 text-xs"
            onClick={() => handleOpenAdvisor('')}
          >
            <MessageCircleQuestion className="h-3.5 w-3.5" />
            {t('advisorOpen')}
          </Button>
          <E2EESecurityPanel {...e2ee} />
          {pendingCount > 0 && (
            <span className="flex h-5 min-w-5 items-center justify-center rounded-full bg-destructive px-1.5 text-[10px] font-bold text-destructive-foreground">
              {pendingCount}
            </span>
          )}
          {loading && (
            <span className="relative flex h-3 w-3">
              <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-primary opacity-75" />
              <span className="relative inline-flex rounded-full h-3 w-3 bg-primary" />
            </span>
          )}
        </div>
      </div>

      <RunStatusChip chatId={chatId} />

      <div className="flex-1 overflow-y-auto p-4 space-y-4">
        <MobilePushDiscoveryBanner />

        <MobileStatusApprovalsSection
          pendingCount={pendingCount}
          inlineRequests={inlineRequests}
          modalRequests={modalRequests}
          desktopViewData={desktopViewData}
          browserViewData={browserViewData}
          desktopLoading={desktopLoading}
          browserLoading={browserLoading}
          snapshotFetchFailed={snapshotFetchFailed}
          snapshotRetrying={snapshotRetrying}
          onRetrySnapshot={retrySnapshot}
          onResolve={resolveRequest}
          onApproveAll={approveAll}
          onRejectAll={rejectAll}
          isApprovalLoading={isApprovalLoading}
        />

        <MobileApprovalsNotice {...chatApprovalSync} />

        <MobileStatusMessageBody
          chatId={chatId}
          lastAssistantMessage={lastAssistantMessage}
          plan={plan}
          activeGoal={activeGoal}
          loading={loading}
          browserViewData={browserViewData}
          desktopViewData={desktopViewData}
          browserLoading={browserLoading}
          desktopLoading={desktopLoading}
          previewTab={previewTab}
          onPreviewTabChange={setPreviewTab}
          previewCollapsed={previewCollapsed}
          onTogglePreviewCollapsed={() => setPreviewCollapsed((v) => !v)}
          lightboxSrc={lightboxSrc}
          onLightboxOpen={setLightboxSrc}
          onLightboxClose={() => setLightboxSrc(null)}
        />
      </div>

      <div className="border-t bg-background/80 backdrop-blur-md pb-safe">
        <MobileQuickCommandComposer
          chatId={chatId}
          loading={loading}
          messages={messages}
          onSubmit={handleSubmitCommand}
          onOpenAdvisor={handleOpenAdvisor}
        />

        {turnStoppable && (
          <div className="px-3 pb-3">
            <Button variant="destructive" className="w-full h-11 text-sm font-medium rounded-xl" onClick={stopMessage}>
              <Square className="mr-2 h-4 w-4 fill-current" />
              {t('stopTask')}
            </Button>
          </div>
        )}
      </div>

      <SessionAdvisorPanel
        chatId={chatId}
        open={advisorOpen}
        onOpenChange={(open) => {
          setAdvisorOpen(open);
          if (!open) {
            setAdvisorQuestion('');
          }
        }}
        initialQuestion={advisorQuestion}
      />
    </div>
  );
}
