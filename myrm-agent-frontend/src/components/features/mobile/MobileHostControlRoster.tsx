'use client';

/**
 * [INPUT]
 * - agents: SpawnOptionAgent[] (from remoteAccessService.getSpawnOptions)
 * - activeSessions: ActiveSession[]
 * - onSelectAgent?: (agentId: string) => void
 * - selectedAgentId?: string
 *
 * [OUTPUT]
 * - MobileHostControlRoster: Quick horizontal agent roster for the mobile shell
 *
 * [POS]
 * Mobile PWA thin client host agent roster. It shows no schedule data: a paired phone's token does not reach the
 * cron endpoints, so there is nothing real to list.
 */

import { useLocale, useTranslations } from 'next-intl';
import { IconActivity, IconUsers, IconCheckCircle } from '@/components/features/icons/PremiumIcons';
import type { SpawnOptionAgent } from '@/services/remoteAccess';
import type { ActiveSession } from '@/services/agentFleet';
import { getBuiltinAgentName } from '@/components/agent/builtin-agent-i18n';

export interface MobileHostControlRosterProps {
  agents: SpawnOptionAgent[];
  activeSessions: ActiveSession[];
  selectedAgentId?: string;
  onSelectAgent?: (agentId: string) => void;
}

export function MobileHostControlRoster({
  agents,
  activeSessions,
  selectedAgentId,
  onSelectAgent,
}: MobileHostControlRosterProps) {
  const t = useTranslations('mobileShell');
  const locale = useLocale();

  return (
    <section aria-label={t('rosterSectionTitle')}>
      <div className="flex items-center justify-between pb-1.5">
        <div className="flex items-center gap-1.5 text-xs font-semibold text-foreground">
          <IconUsers className="h-3.5 w-3.5 text-primary" />
          <span>{t('agentRosterTitle')}</span>
        </div>
        <span className="text-[11px] text-muted-foreground">{t('availableCount', { count: agents.length })}</span>
      </div>

      <div className="flex gap-2 overflow-x-auto pb-1 pt-0.5 no-scrollbar">
        {agents.length === 0 ? (
          <div className="rounded-xl border border-dashed border-border/60 px-3 py-2 text-xs text-muted-foreground">
            {t('noAgentsFound')}
          </div>
        ) : (
          agents.map((agent) => {
            const isSelected = selectedAgentId === agent.id;
            const runningCount = activeSessions.filter(
              (s) => s.agentId === agent.id || s.agentName === agent.name,
            ).length;

            return (
              <button
                key={agent.id}
                type="button"
                onClick={() => onSelectAgent?.(agent.id)}
                className={`flex shrink-0 items-center gap-2 rounded-xl border px-3 py-2 text-left transition-all ${
                  isSelected
                    ? 'border-primary bg-primary/10 shadow-xs'
                    : 'border-border/60 bg-secondary/30 hover:border-border'
                }`}
              >
                <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-background text-xs font-semibold text-foreground">
                  {agent.name.slice(0, 1).toUpperCase()}
                </div>
                <div className="min-w-0 pr-1">
                  <p className="truncate text-xs font-medium text-foreground">
                    {getBuiltinAgentName(agent.id, agent.name, locale)}
                  </p>
                  <div className="flex items-center gap-1 text-[10px] text-muted-foreground">
                    {runningCount > 0 ? (
                      <span className="flex items-center gap-0.5 text-emerald-500 font-medium">
                        <IconActivity className="h-2.5 w-2.5 animate-pulse" />
                        {t('runningTasks', { count: runningCount })}
                      </span>
                    ) : (
                      <span className="flex items-center gap-0.5">
                        <IconCheckCircle className="h-2.5 w-2.5 text-muted-foreground" />
                        {t('idleStatus')}
                      </span>
                    )}
                  </div>
                </div>
              </button>
            );
          })
        )}
      </div>
    </section>
  );
}
