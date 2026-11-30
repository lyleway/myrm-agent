/**
 * Fork Dialog — confirmation dialog for forking conversation from a specific message.
 *
 * I: open, onOpenChange, chatId, messageIndex
 * O: renders Dialog; on confirm calls POST /fork then navigates to new chat. A regular branch of a chat that works in the
 *    repository's own folder may ask for separate copies of its repositories; a branch of a chat that already works in
 *    copies always gets copies of its own, so the dialog only says so.
 */

'use client';

import { useState } from 'react';
import { useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { GitFork, ShieldCheck } from 'lucide-react';
import { Button } from '@/components/primitives/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/primitives/dialog';
import { Input } from '@/components/primitives/input';
import { Label } from '@/components/primitives/label';
import { Switch } from '@/components/primitives/switch';
import { Textarea } from '@/components/primitives/textarea';
import { forkConversation } from '@/services/fork-api';
import { classifyWorktreeError } from '@/services/sessionWorktrees';
import type { IsolationWire } from '@/services/sessionWorktreeTypes';
import { useSessionWorktrees } from '@/hooks/session-worktrees/useSessionWorktrees';
import { useToast } from '@/hooks/shared/useToast';
import useChatStore from '@/store/useChatStore';

interface ForkDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  chatId: string;
  messageIndex: number;
}

/** What to tell the person once the branch exists: where it works, when it works in copies of its own. */
function successText(t: ReturnType<typeof useTranslations>, index: number, isolation: IsolationWire | null): string {
  if (!isolation) {
    return t('successDescription', { index });
  }
  if (isolation.worktrees.length === 0) {
    return t('successNotIsolated', { index });
  }
  const uncommitted = Object.values(isolation.uncommitted_in_source).reduce((total, count) => total + count, 0);
  return t('successIsolated', { index, count: isolation.worktrees.length, uncommitted });
}

export function ForkDialog({ open, onOpenChange, chatId, messageIndex }: ForkDialogProps) {
  const router = useRouter();
  const { toast } = useToast();
  const t = useTranslations('chat.fork');
  const [title, setTitle] = useState('');
  const [forkMode, setForkMode] = useState<'full_clone' | 'acceptance_verifier'>('full_clone');
  const [acceptanceScope, setAcceptanceScope] = useState('');
  const [isolateWorkspace, setIsolateWorkspace] = useState(false);
  const [isForking, setIsForking] = useState(false);
  const { state: worktrees } = useSessionWorktrees(chatId);
  // Until the copies are known the choice is not offered: forking must not wait for it.
  const parentHasCopies = worktrees.status === 'ready' && worktrees.list.worktrees.length > 0;
  const canChooseCopies = forkMode === 'full_clone' && worktrees.status === 'ready' && !parentHasCopies;
  // The server counts messages from 0; people count from 1.
  const messageNumber = messageIndex + 1;

  // A fork cannot be called back once sent, so the dialog stays until the server has answered.
  const handleOpenChange = (next: boolean) => {
    if (!isForking) {
      onOpenChange(next);
    }
  };

  const handleFork = async () => {
    if (useChatStore.getState().loading) {
      toast({
        title: t('failed'),
        description: t('streamingBlocked'),
        variant: 'destructive',
      });
      return;
    }

    setIsForking(true);
    const wantsCopies = canChooseCopies && isolateWorkspace;

    try {
      const response = await forkConversation(chatId, messageIndex, title.trim() || undefined, {
        mode: forkMode,
        acceptanceScope: forkMode === 'acceptance_verifier' ? acceptanceScope.trim() || undefined : undefined,
        isolateWorkspace: wantsCopies || undefined,
      });

      if (response.success && response.data.new_chat_id) {
        toast({
          title: t('success'),
          description: successText(t, messageNumber, response.data.isolation),
        });

        router.push(`/${response.data.new_chat_id}`);
        onOpenChange(false);
      } else {
        throw new Error(t('unknownError'));
      }
    } catch (error) {
      toast({
        title: t('failed'),
        description:
          classifyWorktreeError(error) === 'fork-not-isolated'
            ? t('copiesRefused')
            : error instanceof Error
              ? error.message
              : t('unknownError'),
        variant: 'destructive',
      });
    } finally {
      setIsForking(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogContent className="sm:max-w-[480px]" hideCloseButton={isForking}>
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <GitFork className="h-5 w-5 text-primary" />
            {t('title')}
          </DialogTitle>
          <DialogDescription>{t('description', { index: messageNumber })}</DialogDescription>
        </DialogHeader>

        <div className="grid gap-4 py-3">
          {/* Mode Selector */}
          <div className="grid gap-2">
            <Label className="text-xs font-semibold text-muted-foreground">{t('modeLabel')}</Label>
            <div className="grid grid-cols-2 gap-2">
              <button
                type="button"
                onClick={() => setForkMode('full_clone')}
                aria-pressed={forkMode === 'full_clone'}
                className={`flex flex-col items-start gap-1 p-3 rounded-lg border text-left transition-all ${
                  forkMode === 'full_clone'
                    ? 'border-primary bg-primary/5 shadow-xs'
                    : 'border-border/60 hover:border-border hover:bg-muted/40'
                }`}
              >
                <div className="flex items-center gap-1.5 font-medium text-sm">
                  <GitFork className="h-4 w-4 text-muted-foreground" />
                  {t('modeFullClone')}
                </div>
                <p className="text-xs text-muted-foreground line-clamp-2 leading-relaxed">{t('modeFullCloneDesc')}</p>
              </button>

              <button
                type="button"
                onClick={() => setForkMode('acceptance_verifier')}
                aria-pressed={forkMode === 'acceptance_verifier'}
                className={`flex flex-col items-start gap-1 p-3 rounded-lg border text-left transition-all ${
                  forkMode === 'acceptance_verifier'
                    ? 'border-primary bg-primary/5 shadow-xs'
                    : 'border-border/60 hover:border-border hover:bg-muted/40'
                }`}
              >
                <div className="flex items-center gap-1.5 font-medium text-sm text-primary">
                  <ShieldCheck className="h-4 w-4" />
                  {t('modeAcceptance')}
                </div>
                <p className="text-xs text-muted-foreground line-clamp-2 leading-relaxed">{t('modeAcceptanceDesc')}</p>
              </button>
            </div>
          </div>

          {/* Title input */}
          <div className="grid gap-2">
            <Label htmlFor="fork-title">{t('titleLabel')}</Label>
            <Input
              id="fork-title"
              placeholder={t('titlePlaceholder')}
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !isForking && forkMode !== 'acceptance_verifier') {
                  handleFork();
                }
              }}
              maxLength={255}
            />
          </div>

          {/* Separate copies: a choice for a regular branch of a chat that works in the repository's own folder */}
          {canChooseCopies && (
            <div className="flex items-start justify-between gap-3 rounded-lg border border-border/60 p-3">
              <div className="grid gap-0.5">
                <Label htmlFor="fork-isolate" className="text-sm font-medium">
                  {t('isolateLabel')}
                </Label>
                <p className="text-xs leading-relaxed text-muted-foreground">{t('isolateHint')}</p>
              </div>
              <Switch
                id="fork-isolate"
                checked={isolateWorkspace}
                onCheckedChange={setIsolateWorkspace}
                disabled={isForking}
              />
            </div>
          )}
          {forkMode === 'full_clone' && parentHasCopies && (
            <p className="rounded-lg border border-border/60 bg-muted/40 p-3 text-xs leading-relaxed text-muted-foreground">
              {t('isolatedParent')}
            </p>
          )}

          {/* Acceptance Scope (Only in acceptance_verifier mode) */}
          {forkMode === 'acceptance_verifier' && (
            <div className="grid gap-2">
              <Label htmlFor="fork-acceptance-scope">{t('acceptanceScopeLabel')}</Label>
              <Textarea
                id="fork-acceptance-scope"
                placeholder={t('acceptanceScopePlaceholder')}
                value={acceptanceScope}
                onChange={(e) => setAcceptanceScope(e.target.value)}
                rows={3}
                className="resize-none text-xs"
              />
            </div>
          )}
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)} disabled={isForking}>
            {t('cancel')}
          </Button>
          <Button onClick={handleFork} disabled={isForking}>
            {isForking ? t('creating') : t('create')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
