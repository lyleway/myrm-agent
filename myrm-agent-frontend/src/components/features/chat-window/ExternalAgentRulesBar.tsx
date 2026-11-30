'use client';

/**
 * [INPUT]
 * - @/store/useChatStore (POS: chat session state)
 * - @/store/useApprovalStore (POS: pending approvals; a rule is created when one is approved, so the list is asked again then)
 * - @/services/agentPermissionRules (POS: list and take back the standing permission rules of a chat)
 *
 * [OUTPUT]
 * - ExternalAgentRulesBar: chips for what external agents may do in this chat without asking, each with a way to take it back
 *
 * [POS]
 * Web Chat visibility layer for the standing permission rules of external agents; shown only while rules stand. The person
 * gave each one on an approval card, so every one of them is listed here and revocable at any time. The server is the only
 * judge of which rules still stand: the list is asked again when an approval comes or goes and when the first rule lapses.
 */

import { useCallback, useEffect, useState } from 'react';
import { useLocale, useTranslations } from 'next-intl';
import { ShieldCheck, X } from 'lucide-react';
import { toast } from 'sonner';

import {
  listPermissionRules,
  revokeAllPermissionRules,
  revokePermissionRule,
  type PermissionRule,
} from '@/services/agentPermissionRules';
import useApprovalStore from '@/store/useApprovalStore';
import useChatStore from '@/store/useChatStore';

/** Never asks more often than this for a rule the server still lists after the person's clock says it lapsed. */
const MIN_RELIST_MS = 30_000;

const NO_RULES: PermissionRule[] = [];

interface LoadedRules {
  chatId: string;
  rules: PermissionRule[];
}

export default function ExternalAgentRulesBar() {
  const t = useTranslations('chat.externalAgentRules');
  const locale = useLocale();
  const chatId = useChatStore((state) => state.chatId);
  const pendingApprovals = useApprovalStore((state) => state.queue.length);
  const [loaded, setLoaded] = useState<LoadedRules | null>(null);
  const [lapses, setLapses] = useState(0);
  const [busy, setBusy] = useState(false);

  // Kept with the chat they were listed for, so the rules of the chat just left never show in the next one.
  const rules = chatId && loaded?.chatId === chatId ? loaded.rules : NO_RULES;

  useEffect(() => {
    if (!chatId) {
      return;
    }
    let current = true;
    const show = (listed: PermissionRule[]) => {
      if (current) {
        setLoaded({ chatId, rules: listed });
      }
    };
    listPermissionRules(chatId)
      .then(show)
      .catch(() => show([]));
    return () => {
      current = false;
    };
  }, [chatId, pendingApprovals, lapses]);

  useEffect(() => {
    if (rules.length === 0) {
      return;
    }
    const firstLapse = Math.min(...rules.map((rule) => rule.expiresAt));
    const timer = setTimeout(
      () => setLapses((count) => count + 1),
      Math.max(firstLapse - Date.now() + 1_000, MIN_RELIST_MS),
    );
    return () => clearTimeout(timer);
  }, [rules]);

  const takeBack = useCallback(
    async (revoke: () => Promise<PermissionRule[]>) => {
      if (busy || !chatId) {
        return;
      }
      setBusy(true);
      try {
        setLoaded({ chatId, rules: await revoke() });
      } catch (error) {
        console.error('Failed to take back a standing permission:', error);
        toast.error(t('revokeFailed'));
      } finally {
        setBusy(false);
      }
    },
    [busy, chatId, t],
  );

  if (!chatId || rules.length === 0) {
    return null;
  }

  const clock = new Intl.DateTimeFormat(locale, { hour: '2-digit', minute: '2-digit' });
  return (
    <div
      className="mb-2 flex flex-wrap items-center gap-1.5 rounded-xl border border-border/60 bg-muted/20 px-2 py-1.5 sm:px-2.5"
      data-testid="external-agent-rules-bar"
    >
      <span className="mr-0.5 inline-flex items-center gap-1 text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
        <ShieldCheck className="h-3 w-3 shrink-0" aria-hidden="true" />
        {t('label')}
      </span>
      {rules.map((rule) => (
        <span
          key={rule.id}
          title={t('until', { time: clock.format(rule.expiresAt) })}
          className="inline-flex max-w-full items-center gap-1 rounded-lg border border-border/50 bg-background/80 py-0.5 pl-2 pr-0.5 text-xs transition-colors hover:border-primary/40"
        >
          <span className={rule.kind === 'execute' ? 'truncate font-mono' : 'truncate'}>
            {rule.kind === 'execute'
              ? t('execute', { agent: rule.agent, command: rule.label })
              : t('edit', { agent: rule.agent, folders: rule.label })}
          </span>
          <button
            type="button"
            disabled={busy}
            onClick={() => void takeBack(() => revokePermissionRule(chatId, rule.id))}
            className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-muted-foreground hover:bg-destructive/10 hover:text-destructive-text disabled:opacity-50"
            title={t('revoke')}
            aria-label={t('revoke')}
          >
            <X className="h-3 w-3" aria-hidden="true" />
          </button>
        </span>
      ))}
      {rules.length > 1 && (
        <button
          type="button"
          disabled={busy}
          onClick={() => void takeBack(() => revokeAllPermissionRules(chatId))}
          className="ml-auto rounded-lg px-1.5 py-0.5 text-[11px] text-muted-foreground transition-colors hover:text-destructive-text disabled:opacity-50"
        >
          {t('revokeAll')}
        </button>
      )}
    </div>
  );
}
