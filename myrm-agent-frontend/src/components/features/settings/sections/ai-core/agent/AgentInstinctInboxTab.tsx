'use client';

/**
 * [INPUT] services/skill::listSkillDrafts, approveSkillDraft, rejectSkillDraft (POS: Skill drafts HTTP client)
 * [OUTPUT] AgentInstinctInboxTab: per-agent Agent Draft Inbox panel; an approval the server could not write is reported with
 *          the server's reason instead of as a success
 * [POS] Agent 设置「洞察」tab。审阅后台 growth drafts，不经过全局 ApprovalDrawer。
 */

import { useState, useEffect } from 'react';
import { useTranslations } from 'use-intl';
import { Sparkles, Check, X, Clock } from 'lucide-react';
import { Button } from '@/components/primitives/button';
import { listSkillDrafts, approveSkillDraft, rejectSkillDraft, type SkillDraft } from '@/services/skill';
import { toast } from '@/hooks/shared/useToast';

interface AgentInstinctInboxTabProps {
  agentId: string | null;
  readonly?: boolean;
}

export function AgentInstinctInboxTab({ agentId, readonly }: AgentInstinctInboxTabProps) {
  const t = useTranslations('agent.instinctInbox');
  const [drafts, setDrafts] = useState<SkillDraft[]>([]);
  const [loading, setLoading] = useState(true);
  const [reloadCount, setReloadCount] = useState(0);
  const [listedAgentId, setListedAgentId] = useState(agentId);
  const [processingId, setProcessingId] = useState<string | null>(null);

  // Another agent's inbox opens on the placeholder instead of on the previous agent's drafts.
  if (listedAgentId !== agentId) {
    setListedAgentId(agentId);
    setLoading(true);
  }

  useEffect(() => {
    // A newer request (agent switch, reload after an action) makes this one's answer stale.
    let stale = false;
    listSkillDrafts('PENDING_REVIEW', 100)
      .then((res) => {
        if (!stale) {
          // Filter drafts relevant to this agent (or default if this is the default agent)
          setDrafts(res.drafts.filter((d) => !agentId || d.agent_id === agentId || d.agent_id === 'default'));
        }
      })
      .catch((e) => console.error('Failed to fetch drafts:', e))
      .finally(() => {
        if (!stale) {
          setLoading(false);
        }
      });
    return () => {
      stale = true;
    };
  }, [agentId, reloadCount]);

  // An action refetches behind the placeholder; the placeholder is raised here because an effect would need a second render for it.
  const reloadDrafts = () => {
    setLoading(true);
    setReloadCount((count) => count + 1);
  };

  const handleApprove = async (draft: SkillDraft) => {
    if (processingId) {
      return;
    }
    try {
      setProcessingId(draft.id);
      const result = await approveSkillDraft(draft.id, draft.name || undefined, draft.agent_id || agentId || undefined);
      if (result.materialized === false) {
        // The server puts a draft it could not write back to review, so the card returns and the reason is all the user gets.
        toast({ title: t('approveFailed'), description: result.error, variant: 'destructive' });
      } else {
        toast({ title: t('approveSuccess') });
      }
      reloadDrafts();
    } catch (e) {
      console.error(e);
      toast({ title: t('approveFailed'), variant: 'destructive' });
    } finally {
      setProcessingId(null);
    }
  };

  const handleReject = async (draft: SkillDraft) => {
    if (processingId) {
      return;
    }
    try {
      setProcessingId(draft.id);
      await rejectSkillDraft(draft.id);
      toast({ title: t('rejectSuccess') });
      reloadDrafts();
    } catch (e) {
      console.error(e);
      toast({ title: t('rejectFailed'), variant: 'destructive' });
    } finally {
      setProcessingId(null);
    }
  };

  if (loading) {
    return <div className="p-8 text-center text-muted-foreground animate-pulse">{t('loading')}</div>;
  }

  if (drafts.length === 0) {
    return (
      <div
        data-testid="instinct-inbox-empty"
        className="flex flex-col items-center justify-center py-16 px-4 text-center bg-card/30 rounded-xl border border-border/50 border-dashed"
      >
        <Sparkles className="w-12 h-12 text-muted-foreground/30 mb-4" />
        <h3 className="text-lg font-medium text-foreground">{t('emptyTitle')}</h3>
        <p className="text-sm text-muted-foreground max-w-sm mt-2">{t('emptyDesc')}</p>
      </div>
    );
  }

  return (
    <div className="space-y-4" data-testid="instinct-inbox-panel">
      <div className="mb-4">
        <h3 className="text-sm font-medium text-foreground flex items-center gap-2">
          <Sparkles className="w-4 h-4 text-purple-500" />
          {t('title')}
        </h3>
        <p className="text-xs text-muted-foreground mt-1">{t('desc')}</p>
      </div>

      <div className="space-y-4">
        {drafts.map((draft) => (
          <div
            key={draft.id}
            data-testid="instinct-draft-card"
            data-draft-name={draft.name ?? ''}
            className="bg-card border border-border rounded-xl p-4 overflow-hidden relative group transition-all hover:border-purple-500/30 hover:shadow-md hover:shadow-purple-500/5"
          >
            <div className="flex items-start justify-between gap-4">
              <div className="flex-1 min-w-0">
                <div className="flex items-center gap-2 mb-1">
                  <span className="px-2 py-0.5 rounded-full bg-purple-500/10 text-purple-600 dark:text-purple-400 text-[10px] font-medium tracking-wider uppercase">
                    {t('skillProposalBadge')}
                  </span>
                  <span className="flex items-center gap-1 text-[10px] text-muted-foreground">
                    <Clock className="w-3 h-3" />
                    {new Date(draft.created_at).toLocaleString()}
                  </span>
                </div>
                <h4 className="text-sm font-semibold text-foreground truncate">{draft.name || draft.draft_type}</h4>
                <p className="text-xs text-muted-foreground mt-1.5 line-clamp-3 leading-relaxed">{draft.description}</p>
              </div>

              {!readonly && (
                <div className="flex flex-col gap-2 shrink-0">
                  <Button
                    size="sm"
                    data-testid="instinct-approve-btn"
                    onClick={() => handleApprove(draft)}
                    disabled={processingId === draft.id}
                    className="h-8 gap-1.5 bg-purple-600 hover:bg-purple-700 text-white"
                  >
                    <Check className="w-3.5 h-3.5" />
                    {t('approveBtn')}
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    data-testid="instinct-dismiss-btn"
                    onClick={() => handleReject(draft)}
                    disabled={processingId === draft.id}
                    className="h-8 gap-1.5 text-muted-foreground hover:text-destructive-text"
                  >
                    <X className="w-3.5 h-3.5" />
                    {t('dismissBtn')}
                  </Button>
                </div>
              )}
            </div>

            {draft.content && (
              <div className="mt-4 pt-3 border-t border-border/50">
                <p className="text-[10px] font-medium text-muted-foreground uppercase tracking-wider mb-2">
                  {t('proposedRulesLabel')}:
                </p>
                <div className="bg-muted/50 rounded-lg p-3 overflow-x-auto">
                  <pre className="text-[11px] font-mono text-foreground/80 whitespace-pre-wrap break-all">
                    {draft.content.length > 300 ? draft.content.substring(0, 300) + '...' : draft.content}
                  </pre>
                </div>
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}
