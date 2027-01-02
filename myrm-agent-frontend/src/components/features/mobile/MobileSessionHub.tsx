
/**
 * [INPUT]
 * - remoteAccessService (sessions, spawn-options, pairing token)
 * - useMobileViewportAdapter & MobileShellStatusBar (native shell perception)
 * - MobileHostControlRoster & MobilePwaInstallGuide (parity pack controls)
 *
 * [OUTPUT]
 * - MobileSessionHub: Complete native mobile shell parity control hub (< 370 lines)
 *
 * [POS]
 * Mobile PWA thin-client primary landing hub with dual-zone sessions, quick capture, and shell perception.
 */

import { useRouter } from '@/lib/router';
import { useTranslations } from 'use-intl';
import { useCallback, useEffect, useState } from 'react';
import { IconActivity, IconShieldCheck } from '@/components/features/icons/PremiumIcons';
import { scheduleMobilePairRefresh, storeMobilePairToken } from '@/lib/mobileRemote';
import { useE2EEStatus } from '@/lib/e2ee/useE2EEStatus';
import E2EESecurityPanel from '@/components/features/e2ee/E2EESecurityPanel';
import { cancelActiveChatAgent } from '@/services/chat';
import { showI18nToast } from '@/services/i18nToastService';
import type { ActiveSession, RecentSession, CurtainStatus } from '@/services/agentFleet';
import { remoteAccessService } from '@/services/remoteAccess';
import type { SpawnOptionAgent, SpawnOptionProject } from '@/services/remoteAccess';
import MobileQuickCaptureDrawer from './MobileQuickCaptureDrawer';
import { MobileQuickCaptureFab } from './MobileQuickCaptureFab';
import { useMobileViewportAdapter } from './useMobileViewportAdapter';
import { MobileShellStatusBar } from './MobileShellStatusBar';
import { MobileHostControlRoster } from './MobileHostControlRoster';
import { MobilePwaInstallGuide } from './MobilePwaInstallGuide';
import { MobilePushDiscoveryBanner } from '@/components/features/chat-window/mobile/MobilePushDiscoveryBanner';
import { MobileSessionLists } from './MobileSessionLists';
import { MobileTaskSpawnForm } from './MobileTaskSpawnForm';

const AUTOSTART_SESSION_KEY = 'myrm_mobile_autostart_message';

export default function MobileSessionHub() {
  const t = useTranslations('mobileHub');
  const router = useRouter();

  const { isStandalone } = useMobileViewportAdapter();
  const e2ee = useE2EEStatus();

  const [sessions, setSessions] = useState<ActiveSession[]>([]);
  const [recentSessions, setRecentSessions] = useState<RecentSession[]>([]);
  const [slots, setSlots] = useState<{ max: number; available: number } | null>(null);
  const [curtain, setCurtain] = useState<CurtainStatus | null>(null);
  const [pendingTaskApprovals, setPendingTaskApprovals] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [openingChatId, setOpeningChatId] = useState<string | null>(null);
  const [stoppingChatId, setStoppingChatId] = useState<string | null>(null);

  const [agents, setAgents] = useState<SpawnOptionAgent[]>([]);
  const [projects, setProjects] = useState<SpawnOptionProject[]>([]);
  const [selectedAgentId, setSelectedAgentId] = useState('');
  const [selectedProjectId, setSelectedProjectId] = useState('');
  const [taskMessage, setTaskMessage] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [optionsLoaded, setOptionsLoaded] = useState(false);
  const [captureDrawerOpen, setCaptureDrawerOpen] = useState(false);

  const slotsFull = slots !== null && slots.available <= 0;

  const loadSessions = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await remoteAccessService.getMobileSessions();
      setSessions(data.activeSessions ?? []);
      setRecentSessions(data.recentSessions ?? []);
      setSlots({ max: data.maxConcurrent ?? 0, available: data.availableSlots ?? 0 });
      setCurtain(data.curtain ?? null);
      setPendingTaskApprovals(data.pendingTaskApprovals ?? 0);
    } catch (err) {
      setError(err instanceof Error ? err.message : t('loadFailed'));
      setSessions([]);
      setRecentSessions([]);
      setSlots(null);
      setCurtain(null);
      setPendingTaskApprovals(0);
    } finally {
      setLoading(false);
    }
  }, [t]);

  useEffect(() => scheduleMobilePairRefresh(), []);

  useEffect(() => {
    const initialTimer = window.setTimeout(() => void loadSessions(), 0);
    const timer = window.setInterval(() => void loadSessions(), 5000);
    return () => {
      window.clearTimeout(initialTimer);
      window.clearInterval(timer);
    };
  }, [loadSessions]);

  const applySpawnOptions = useCallback(
    (opts: { agents: SpawnOptionAgent[]; projects: SpawnOptionProject[]; defaultAgentId?: string | null }) => {
      setAgents(opts.agents);
      setProjects(opts.projects);
      setSelectedAgentId((prev) => prev || opts.defaultAgentId || opts.agents[0]?.id || '');
      setOptionsLoaded(true);
    },
    [],
  );

  useEffect(() => {
    let cancelled = false;
    void remoteAccessService
      .getSpawnOptions()
      .then((opts) => {
        if (!cancelled) {
          applySpawnOptions(opts);
        }
      })
      .catch(() => {
        // Background pre-load failure stays silent; expanding the task form retries explicitly.
      });
    return () => {
      cancelled = true;
    };
  }, [applySpawnOptions]);

  const loadSpawnOptions = useCallback(async () => {
    if (optionsLoaded) {
      return;
    }
    try {
      applySpawnOptions(await remoteAccessService.getSpawnOptions());
    } catch {
      setError(t('loadOptionsFailed'));
    }
  }, [applySpawnOptions, optionsLoaded, t]);

  const handleConvertToTask = useCallback(
    (content: string) => {
      setTaskMessage(content);
      void loadSpawnOptions();
    },
    [loadSpawnOptions],
  );

  const handleSubmit = useCallback(async () => {
    const text = taskMessage.trim();
    if (!text || !selectedAgentId || slotsFull) {
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const result = await remoteAccessService.spawnMobileSession({
        agentId: selectedAgentId,
        projectId: selectedProjectId || undefined,
        initialMessage: text,
      });
      storeMobilePairToken(result.token);
      sessionStorage.setItem(AUTOSTART_SESSION_KEY, text);
      setTaskMessage('');
      router.push(result.mobilePath);
    } catch (err) {
      setError(err instanceof Error ? err.message : t('spawnFailed'));
    } finally {
      setSubmitting(false);
    }
  }, [taskMessage, selectedAgentId, selectedProjectId, slotsFull, router, t]);

  const openSession = useCallback(
    async (chatId: string) => {
      setOpeningChatId(chatId);
      setError(null);
      try {
        const { token, mobilePath } = await remoteAccessService.createPairingToken(chatId);
        storeMobilePairToken(token);
        router.push(mobilePath);
      } catch (err) {
        setError(err instanceof Error ? err.message : t('openFailed'));
        setOpeningChatId(null);
      }
    },
    [router, t],
  );

  const stopSession = useCallback(
    async (chatId: string) => {
      setStoppingChatId(chatId);
      try {
        await cancelActiveChatAgent(chatId);
        showI18nToast('agent.mobileCommand.stopTaskSuccess', undefined, { type: 'success' });
        await loadSessions();
      } catch {
        showI18nToast('agent.mobileCommand.stopTaskFailed', undefined, { type: 'warning' });
      } finally {
        setStoppingChatId(null);
      }
    },
    [loadSessions],
  );

  const sectionsVisible = sessions.length > 0 || recentSessions.length > 0;

  return (
    <main className="min-h-dvh bg-background text-foreground">
      <MobileShellStatusBar
        isConnecting={loading}
        hasError={Boolean(error)}
        onRetry={() => void loadSessions()}
        hostName="Myrm Host"
        isStandalone={isStandalone}
      />

      <div className="mx-auto flex w-full max-w-lg flex-col gap-5 px-4 pt-12 pb-24 sm:px-6">
        <header className="space-y-1.5">
          <p className="inline-flex items-center gap-1.5 text-[11px] font-medium uppercase tracking-wider text-muted-foreground">
            <IconActivity className="h-3.5 w-3.5 text-primary" />
            {t('badge')}
          </p>
          <h1 className="text-xl font-semibold tracking-tight sm:text-2xl">{t('title')}</h1>
          <p className="text-xs leading-relaxed text-muted-foreground">{t('subtitle')}</p>
          {curtain?.available && curtain.active ? (
            <output
              data-testid="curtain-shield-badge"
              className="inline-flex items-center gap-2 rounded-full border border-primary/30 bg-primary/10 px-3 py-1 text-xs font-medium text-primary"
              aria-live="polite"
            >
              <IconShieldCheck className="h-3.5 w-3.5" />
              {t('curtainActive')}
            </output>
          ) : null}
          {pendingTaskApprovals > 0 ? (
            <output
              data-testid="pending-task-approvals-hint"
              className="inline-flex items-center gap-2 rounded-full border border-primary/30 bg-primary/10 px-3 py-1 text-xs font-medium text-primary"
              aria-live="polite"
            >
              <IconShieldCheck className="h-3.5 w-3.5" />
              {t('pendingTaskApprovals', { count: pendingTaskApprovals })}
            </output>
          ) : null}
          <E2EESecurityPanel {...e2ee} />
          <MobilePushDiscoveryBanner />
        </header>

        <MobileHostControlRoster
          agents={agents}
          activeSessions={sessions}
          selectedAgentId={selectedAgentId}
          onSelectAgent={(id) => setSelectedAgentId(id)}
        />

        {loading && sessions.length === 0 && recentSessions.length === 0 ? (
          <div className="rounded-2xl border border-border/60 bg-card px-4 py-8 text-center text-sm text-muted-foreground shadow-xs">
            {t('loading')}
          </div>
        ) : null}

        {error ? (
          <div className="rounded-2xl border border-destructive/30 bg-destructive/10 px-4 py-3 text-sm text-destructive-text">
            {error}
          </div>
        ) : null}

        {!loading && !error && !sectionsVisible ? (
          <div className="rounded-2xl border border-dashed border-border/80 bg-card/50 px-4 py-10 text-center text-sm text-muted-foreground">
            {t('empty')}
          </div>
        ) : null}

        {sectionsVisible ? (
          <MobileSessionLists
            sessions={sessions}
            recentSessions={recentSessions}
            slots={slots}
            slotsFull={slotsFull}
            openingChatId={openingChatId}
            stoppingChatId={stoppingChatId}
            onOpenSession={(chatId) => void openSession(chatId)}
            onStopSession={(chatId) => void stopSession(chatId)}
          />
        ) : null}

        <MobileTaskSpawnForm
          agents={agents}
          projects={projects}
          slotsFull={slotsFull}
          submitting={submitting}
          selectedAgentId={selectedAgentId}
          onSelectAgent={setSelectedAgentId}
          selectedProjectId={selectedProjectId}
          onSelectProject={setSelectedProjectId}
          taskMessage={taskMessage}
          onTaskMessageChange={setTaskMessage}
          onSubmit={handleSubmit}
          onOpenOptions={() => void loadSpawnOptions()}
        />

        <p className="text-center text-[11px] text-muted-foreground">{t('footer')}</p>
      </div>

      <MobileQuickCaptureFab onClick={() => setCaptureDrawerOpen(true)} />
      <MobileQuickCaptureDrawer
        open={captureDrawerOpen}
        onClose={() => setCaptureDrawerOpen(false)}
        onConvertToTask={handleConvertToTask}
      />
      <MobilePwaInstallGuide />
    </main>
  );
}
