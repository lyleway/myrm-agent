'use client';

/**
 * [INPUT]
 * - sessions: ActiveSession[]
 * - recentSessions: RecentSession[]
 * - slots: { max: number; available: number } | null
 * - slotsFull: boolean
 * - openingChatId / stoppingChatId: string | null
 * - onOpenSession / onStopSession: (chatId: string) => void
 *
 * [OUTPUT]
 * - MobileSessionLists: Dual-zone active and recently completed session lists for MobileSessionHub
 *
 * [POS]
 * Extracted subcomponent keeping MobileSessionHub strictly under the 400-line ceiling.
 */

import { useLocale, useTranslations } from 'next-intl';
import {
  IconActivity,
  IconArrowRight,
  IconCheckCircle,
  IconClock,
  IconUsers,
  IconX,
} from '@/components/features/icons/PremiumIcons';
import { formatRelativeTime } from '@/lib/utils/relativeTime';
import type { ActiveSession, RecentSession } from '@/services/agentFleet';
import { getBuiltinAgentName } from '@/components/agent/builtin-agent-i18n';

function agentDisplayName(agentId: string | null, agentName: string | null, fallback: string, locale: string): string {
  return getBuiltinAgentName(agentId ?? '', agentName ?? fallback, locale);
}

export interface MobileSessionListsProps {
  sessions: ActiveSession[];
  recentSessions: RecentSession[];
  slots: { max: number; available: number } | null;
  slotsFull: boolean;
  openingChatId: string | null;
  stoppingChatId: string | null;
  onOpenSession: (chatId: string) => void;
  onStopSession: (chatId: string) => void;
}

export function MobileSessionLists({
  sessions,
  recentSessions,
  slots,
  slotsFull,
  openingChatId,
  stoppingChatId,
  onOpenSession,
  onStopSession,
}: MobileSessionListsProps) {
  const t = useTranslations('mobileHub');
  const locale = useLocale();
  const usedSlots = slots ? Math.max(0, slots.max - slots.available) : sessions.length;
  const maxSlots = slots?.max ?? 0;

  return (
    <>
      <section className="space-y-3">
        <div className="flex items-center justify-between gap-3">
          <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
            <IconActivity className="h-4 w-4 text-primary" />
            {t('sectionActive')}
          </h2>
          {slots ? (
            <span
              className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[11px] font-medium ${
                slotsFull ? 'bg-destructive/10 text-destructive-text' : 'bg-secondary text-muted-foreground'
              }`}
            >
              <IconUsers className="h-3 w-3" />
              {t('slotsBadge', { used: usedSlots, max: maxSlots })}
            </span>
          ) : null}
        </div>

        {sessions.length === 0 ? (
          <p className="rounded-2xl border border-dashed border-border/80 bg-card/50 px-4 py-6 text-center text-sm text-muted-foreground">
            {t('activeEmpty')}
          </p>
        ) : (
          <ul className="flex flex-col gap-3">
            {sessions.map((session) => {
              const displayName = agentDisplayName(session.agentId, session.agentName, session.agentType, locale);
              const stopping = stoppingChatId === session.chatId;
              return (
                <li key={session.chatId}>
                  <div className="group rounded-2xl border border-border/60 bg-card p-4 shadow-xs transition-colors hover:border-primary/40 hover:bg-accent/30">
                    <button
                      type="button"
                      onClick={() => onOpenSession(session.chatId)}
                      disabled={openingChatId === session.chatId}
                      aria-label={displayName}
                      className="block w-full text-left disabled:cursor-wait disabled:opacity-70"
                    >
                      <div className="flex items-center justify-between gap-3">
                        <div className="min-w-0 space-y-1">
                          <p className="truncate text-sm font-semibold text-foreground">{displayName}</p>
                          <p className="truncate font-mono text-[11px] text-muted-foreground">{session.chatId}</p>
                        </div>
                        <div className="flex shrink-0 flex-col items-end gap-1">
                          <span className="rounded-full bg-primary/10 px-2 py-0.5 text-[11px] font-medium text-primary">
                            {openingChatId === session.chatId
                              ? t('opening')
                              : t('elapsed', { seconds: session.elapsedSeconds })}
                          </span>
                          <IconArrowRight className="h-4 w-4 text-muted-foreground transition-transform group-hover:translate-x-0.5 group-hover:text-primary" />
                        </div>
                      </div>
                    </button>
                    <div className="mt-3 flex items-center justify-end border-t border-border/50 pt-3">
                      <button
                        type="button"
                        onClick={() => onStopSession(session.chatId)}
                        disabled={stopping}
                        className="inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-[11px] font-medium text-destructive-text transition-colors hover:bg-destructive/10 disabled:opacity-60"
                      >
                        <IconX className="h-3 w-3" />
                        {stopping ? t('stopping') : t('stop')}
                      </button>
                    </div>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </section>

      <section className="space-y-3">
        <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
          <IconCheckCircle className="h-4 w-4 text-primary" />
          {t('sectionRecent')}
        </h2>
        {recentSessions.length === 0 ? (
          <p className="rounded-2xl border border-dashed border-border/80 bg-card/50 px-4 py-6 text-center text-sm text-muted-foreground">
            {t('recentEmpty')}
          </p>
        ) : (
          <ul className="flex flex-col gap-3">
            {recentSessions.map((chat) => (
              <li key={chat.chatId}>
                <button
                  type="button"
                  onClick={() => onOpenSession(chat.chatId)}
                  disabled={openingChatId === chat.chatId}
                  aria-label={chat.title || chat.chatId}
                  className="group block w-full rounded-2xl border border-border/60 bg-card p-4 text-left shadow-xs transition-colors hover:border-primary/40 hover:bg-accent/30 disabled:cursor-wait disabled:opacity-70"
                >
                  <div className="flex items-center justify-between gap-3">
                    <div className="min-w-0 space-y-1">
                      <p className="truncate text-sm font-semibold text-foreground">{chat.title || chat.chatId}</p>
                      <p className="truncate text-[11px] text-muted-foreground">
                        {agentDisplayName(chat.agentId, chat.agentName, t('agentFallback'), locale)}
                      </p>
                    </div>
                    <div className="flex shrink-0 flex-col items-end gap-1">
                      <span className="inline-flex items-center gap-1 rounded-full bg-secondary px-2 py-0.5 text-[11px] font-medium text-muted-foreground">
                        <IconClock className="h-3 w-3" />
                        {formatRelativeTime(chat.updatedAt, locale)}
                      </span>
                      <IconArrowRight className="h-4 w-4 text-muted-foreground transition-transform group-hover:translate-x-0.5 group-hover:text-primary" />
                    </div>
                  </div>
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>
    </>
  );
}
