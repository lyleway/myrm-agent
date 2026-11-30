'use client';

/**
 * [INPUT]
 * - @/services/sessionWorktrees::removeWorktree, undeliveredFileCount (POS: remove a copy; how many files a refusal would have lost)
 * - @/hooks/session-worktrees/useWorktreeAction (POS: one request at a time, a failure said in the user's language)
 * - useTranslations from next-intl (namespace: 'sessionWorktrees')
 *
 * [OUTPUT]
 * - RemoveDialog: Removes a copy; losing uncommitted files needs the person's explicit say
 *
 * [POS]
 * Removing a copy gives the chat back its own folder. Commits stay on the copy's branch in the repository, but files that
 * were never committed would be gone, so they are counted first and the person has to choose to discard them: the server
 * enforces the same rule, so a copy that changed after the list was read is refused with its true count.
 */

import { useState } from 'react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/primitives/button';
import { Checkbox } from '@/components/primitives/checkbox';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/primitives/dialog';
import { Label } from '@/components/primitives/label';
import { useWorktreeAction } from '@/hooks/session-worktrees/useWorktreeAction';
import { toast } from '@/lib/utils/toast';
import { removeWorktree, undeliveredFileCount } from '@/services/sessionWorktrees';
import type { WorktreeState } from '@/services/sessionWorktreeTypes';
import { folderName } from './folderName';

interface RemoveDialogProps {
  open: boolean;
  chatId: string;
  state: WorktreeState;
  onClose: () => void;
  onDone: () => void;
}

export function RemoveDialog({ open, chatId, state, onClose, onDone }: RemoveDialogProps) {
  const t = useTranslations('sessionWorktrees');
  const [discard, setDiscard] = useState(false);
  const [refusedFiles, setRefusedFiles] = useState(0);
  const { busy, error, run, clearError } = useWorktreeAction();
  const { worktree } = state;
  const files = Math.max(state.files.length, refusedFiles);
  const commits = state.commits ?? 0;
  const needsConsent = files > 0;

  const close = () => {
    if (busy) {
      return;
    }
    clearError();
    setDiscard(false);
    setRefusedFiles(0);
    onClose();
  };
  const remove = async () => {
    if (busy || (needsConsent && !discard)) {
      return;
    }
    const removal = await run(
      () => removeWorktree(chatId, worktree.id, discard),
      (failure) => setRefusedFiles(undeliveredFileCount(failure)),
    );
    if (removal) {
      toast.success(
        removal.keptBranch
          ? t('remove.doneKept', { branch: removal.keptBranch, count: removal.keptCommits })
          : t('remove.done'),
      );
      setDiscard(false);
      setRefusedFiles(0);
      onDone();
    }
  };

  return (
    <Dialog open={open} onOpenChange={(next) => !next && close()}>
      <DialogContent className="sm:max-w-[480px]" hideCloseButton={busy}>
        <DialogHeader>
          <DialogTitle>{t('remove.title', { name: folderName(worktree.sourceRoot) })}</DialogTitle>
          <DialogDescription>{t('remove.description')}</DialogDescription>
        </DialogHeader>
        <div className="grid gap-3 py-2">
          {commits > 0 ? (
            <p className="text-xs text-muted-foreground">{t('remove.commitsStay', { count: commits })}</p>
          ) : null}
          {needsConsent ? (
            <div className="flex items-start gap-2 rounded-xl border border-destructive/30 bg-destructive/5 p-3">
              <Checkbox
                id="worktree-discard"
                checked={discard}
                onCheckedChange={(checked) => setDiscard(checked === true)}
                disabled={busy}
                className="mt-0.5"
              />
              <Label htmlFor="worktree-discard" className="text-xs leading-relaxed">
                {t('remove.discard', { count: files })}
              </Label>
            </div>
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
          <Button variant="destructive" onClick={() => void remove()} disabled={busy || (needsConsent && !discard)}>
            {busy ? t('remove.removing') : t('remove.confirm')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
