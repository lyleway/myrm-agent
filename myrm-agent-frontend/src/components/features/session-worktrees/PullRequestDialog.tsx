'use client';

/**
 * [INPUT]
 * - @/services/sessionWorktrees::openPullRequest (POS: opens a pull request of the pushed branch)
 * - @/services/sessionWorktreeTypes::PullRequest, WorktreeState (type only)
 * - @/hooks/session-worktrees/useWorktreeAction, useWorktreeFailureText (POS: one request at a time, failures in the user's language)
 * - useTranslations from next-intl (namespace: 'sessionWorktrees')
 *
 * [OUTPUT]
 * - PullRequestDialog: Asks for a title and opens a pull request; says where to open it by hand when this computer cannot
 *
 * [POS]
 * The last delivery step. Opening a pull request needs the GitHub CLI signed in on the machine; without it the server answers
 * with the reason and a link to the website's own form, so the person is never left with a pushed branch and no way on.
 */

import { useState } from 'react';
import { useTranslations } from 'next-intl';
import { ExternalLink } from 'lucide-react';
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
import { Textarea } from '@/components/primitives/textarea';
import { useWorktreeAction } from '@/hooks/session-worktrees/useWorktreeAction';
import { useWorktreeFailureText } from '@/hooks/session-worktrees/useWorktreeFailureText';
import { openPullRequest } from '@/services/sessionWorktrees';
import type { PullRequest, WorktreeState } from '@/services/sessionWorktreeTypes';

const TITLE_MAX_LENGTH = 300;
const BODY_MAX_LENGTH = 20000;

interface PullRequestDialogProps {
  open: boolean;
  chatId: string;
  state: WorktreeState;
  onClose: () => void;
}

function OutsideLink({ href, children }: { href: string; children: React.ReactNode }) {
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      className="inline-flex items-center gap-1.5 text-sm font-medium text-primary underline-offset-4 hover:underline"
    >
      {children}
      <ExternalLink className="size-3.5" aria-hidden="true" />
    </a>
  );
}

export function PullRequestDialog({ open, chatId, state, onClose }: PullRequestDialogProps) {
  const t = useTranslations('sessionWorktrees');
  const failureText = useWorktreeFailureText();
  const [title, setTitle] = useState('');
  const [body, setBody] = useState('');
  const [base, setBase] = useState(state.worktree.baseBranch ?? '');
  const [outcome, setOutcome] = useState<PullRequest | null>(null);
  const { busy, error, run, clearError } = useWorktreeAction();
  const trimmedTitle = title.trim();

  const close = () => {
    if (busy) {
      return;
    }
    clearError();
    setOutcome(null);
    onClose();
  };
  const submit = async () => {
    if (!trimmedTitle || busy) {
      return;
    }
    const result = await run(() =>
      openPullRequest(chatId, state.worktree.id, { title: trimmedTitle, body: body.trim(), base: base.trim() || null }),
    );
    if (result) {
      setOutcome(result);
    }
  };

  return (
    <Dialog open={open} onOpenChange={(next) => !next && close()}>
      <DialogContent className="sm:max-w-[520px]" hideCloseButton={busy}>
        <DialogHeader>
          <DialogTitle>{t('pullRequest.title')}</DialogTitle>
          <DialogDescription>{t('pullRequest.description', { branch: state.worktree.branch })}</DialogDescription>
        </DialogHeader>

        {outcome ? (
          <div className="grid gap-3 py-2" aria-live="polite">
            {outcome.url ? (
              <>
                <p className="text-sm">{t('pullRequest.opened')}</p>
                <OutsideLink href={outcome.url}>{t('pullRequest.view')}</OutsideLink>
              </>
            ) : (
              <>
                <p className="text-sm text-muted-foreground">
                  {outcome.reason ? failureText(outcome.reason) : t('pullRequest.notOpened')}
                </p>
                {outcome.compareUrl ? (
                  <OutsideLink href={outcome.compareUrl}>{t('pullRequest.openByHand')}</OutsideLink>
                ) : null}
              </>
            )}
          </div>
        ) : (
          <div className="grid gap-3 py-2">
            <div className="grid gap-2">
              <Label htmlFor="worktree-pr-title">{t('pullRequest.titleLabel')}</Label>
              <Input
                id="worktree-pr-title"
                value={title}
                onChange={(event) => setTitle(event.target.value)}
                maxLength={TITLE_MAX_LENGTH}
                disabled={busy}
              />
            </div>
            <div className="grid gap-2">
              <Label htmlFor="worktree-pr-body">{t('pullRequest.bodyLabel')}</Label>
              <Textarea
                id="worktree-pr-body"
                value={body}
                onChange={(event) => setBody(event.target.value)}
                maxLength={BODY_MAX_LENGTH}
                rows={4}
                disabled={busy}
                className="resize-none"
              />
            </div>
            <div className="grid gap-2">
              <Label htmlFor="worktree-pr-base">{t('pullRequest.baseLabel')}</Label>
              <Input
                id="worktree-pr-base"
                value={base}
                onChange={(event) => setBase(event.target.value)}
                maxLength={255}
                disabled={busy}
                className="font-mono"
              />
            </div>
            {error ? (
              <p role="alert" className="text-xs text-destructive-text">
                {error}
              </p>
            ) : null}
          </div>
        )}

        <DialogFooter>
          <Button variant="outline" onClick={close} disabled={busy}>
            {outcome ? t('close') : t('cancel')}
          </Button>
          {outcome ? null : (
            <Button onClick={() => void submit()} disabled={!trimmedTitle || busy}>
              {busy ? t('pullRequest.opening') : t('pullRequest.confirm')}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
