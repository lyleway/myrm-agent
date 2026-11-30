'use client';

/**
 * [INPUT]
 * - @/services/sessionWorktrees::readPushTarget, pushWorktree, classifyWorktreeError (POS: where a push would go, and the push)
 * - @/hooks/session-worktrees/useWorktreeAction, useWorktreeFailureText (POS: one request at a time, failures in the user's language)
 * - useTranslations from next-intl (namespace: 'sessionWorktrees')
 *
 * [OUTPUT]
 * - PushDialog: Shows where the branch would be pushed and pushes it once the person agrees
 *
 * [POS]
 * Pushing sends the person's commits to a server with their git account, so the address is read first and shown, and the
 * push carries it back: a remote that points elsewhere by then is refused by the server before anything is sent.
 */

import { useEffect, useState } from 'react';
import { useTranslations } from 'next-intl';
import { Loader2 } from 'lucide-react';
import { Button } from '@/components/primitives/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/primitives/dialog';
import { useWorktreeAction } from '@/hooks/session-worktrees/useWorktreeAction';
import { useWorktreeFailureText } from '@/hooks/session-worktrees/useWorktreeFailureText';
import { toast } from '@/lib/utils/toast';
import { classifyWorktreeError, pushWorktree, readPushTarget } from '@/services/sessionWorktrees';
import type { PushTarget, WorktreeFailure, WorktreeState } from '@/services/sessionWorktreeTypes';

type Target =
  { status: 'loading' } | { status: 'ready'; target: PushTarget } | { status: 'failed'; failure: WorktreeFailure };

interface PushDialogProps {
  open: boolean;
  chatId: string;
  state: WorktreeState;
  onClose: () => void;
  onDone: () => void;
}

export function PushDialog({ open, chatId, state, onClose, onDone }: PushDialogProps) {
  const t = useTranslations('sessionWorktrees');
  const failureText = useWorktreeFailureText();
  const [target, setTarget] = useState<Target>({ status: 'loading' });
  const { busy, error, run, clearError } = useWorktreeAction();
  const worktreeId = state.worktree.id;

  // Every opening reads the destination again, since the remote may have changed since the last one.
  const readKey = open ? `${chatId}:${worktreeId}` : null;
  const [seenKey, setSeenKey] = useState(readKey);
  if (readKey !== seenKey) {
    setSeenKey(readKey);
    if (readKey !== null) {
      setTarget({ status: 'loading' });
    }
  }

  useEffect(() => {
    if (!open) {
      return undefined;
    }
    let cancelled = false;
    readPushTarget(chatId, worktreeId)
      .then((read) => {
        if (!cancelled) {
          setTarget({ status: 'ready', target: read });
        }
      })
      .catch((failure: unknown) => {
        if (!cancelled) {
          setTarget({ status: 'failed', failure: classifyWorktreeError(failure) });
        }
      });
    return () => {
      cancelled = true;
    };
  }, [open, chatId, worktreeId]);

  const close = () => {
    if (!busy) {
      clearError();
      onClose();
    }
  };
  const push = async () => {
    if (target.status !== 'ready' || busy) {
      return;
    }
    const pushed = await run(() => pushWorktree(chatId, worktreeId, target.target.url));
    if (pushed) {
      toast.success(t('push.done', { branch: state.worktree.branch }));
      onDone();
    }
  };

  return (
    <Dialog open={open} onOpenChange={(next) => !next && close()}>
      <DialogContent className="sm:max-w-[480px]" hideCloseButton={busy}>
        <DialogHeader>
          <DialogTitle>{t('push.title')}</DialogTitle>
          <DialogDescription>{t('push.description', { branch: state.worktree.branch })}</DialogDescription>
        </DialogHeader>
        <div className="grid gap-2 py-2">
          {target.status === 'loading' ? (
            <output className="flex items-center gap-2 text-xs text-muted-foreground">
              <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
              {t('push.checking')}
            </output>
          ) : null}
          {target.status === 'ready' ? (
            <div className="rounded-xl border border-border/60 bg-muted/40 p-3">
              <p className="text-xs text-muted-foreground">{t('push.destination', { remote: target.target.remote })}</p>
              <p className="mt-1 break-all font-mono text-xs">{target.target.url}</p>
            </div>
          ) : null}
          {target.status === 'failed' ? (
            <p role="alert" className="text-xs text-destructive-text">
              {failureText(target.failure)}
            </p>
          ) : null}
          {error ? (
            <p role="alert" className="text-xs text-destructive-text">
              {error}
            </p>
          ) : null}
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={close} disabled={busy}>
            {t('cancel')}
          </Button>
          <Button onClick={() => void push()} disabled={target.status !== 'ready' || busy}>
            {busy ? t('push.pushing') : t('push.confirm')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
