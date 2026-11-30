'use client';

/**
 * [INPUT]
 * - @/services/sessionWorktrees::commitWorktree (POS: commit everything the copy changed on its own branch)
 * - @/hooks/session-worktrees/useWorktreeAction (POS: one request at a time, a failure said in the user's language)
 * - useTranslations from next-intl (namespace: 'sessionWorktrees')
 *
 * [OUTPUT]
 * - CommitDialog: Asks for a commit message and commits the copy's uncommitted files
 *
 * [POS]
 * The first delivery step. It commits on the copy's own branch only, so nothing leaves the machine and nothing in the
 * person's own folder changes.
 */

import { useState } from 'react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/primitives/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/primitives/dialog';
import { Label } from '@/components/primitives/label';
import { Textarea } from '@/components/primitives/textarea';
import { useWorktreeAction } from '@/hooks/session-worktrees/useWorktreeAction';
import { toast } from '@/lib/utils/toast';
import { commitWorktree } from '@/services/sessionWorktrees';
import type { WorktreeState } from '@/services/sessionWorktreeTypes';

const MESSAGE_MAX_LENGTH = 4000;

interface CommitDialogProps {
  open: boolean;
  chatId: string;
  state: WorktreeState;
  onClose: () => void;
  onDone: () => void;
}

export function CommitDialog({ open, chatId, state, onClose, onDone }: CommitDialogProps) {
  const t = useTranslations('sessionWorktrees');
  const [message, setMessage] = useState('');
  const { busy, error, run, clearError } = useWorktreeAction();
  const trimmed = message.trim();

  const close = () => {
    if (!busy) {
      clearError();
      onClose();
    }
  };
  const commit = async () => {
    if (!trimmed || busy) {
      return;
    }
    const committed = await run(() => commitWorktree(chatId, state.worktree.id, trimmed));
    if (committed) {
      toast.success(t('commit.done', { count: committed.files }));
      setMessage('');
      onDone();
    }
  };

  return (
    <Dialog open={open} onOpenChange={(next) => !next && close()}>
      <DialogContent className="sm:max-w-[480px]" hideCloseButton={busy}>
        <DialogHeader>
          <DialogTitle>{t('commit.title')}</DialogTitle>
          <DialogDescription>
            {t('commit.description', { count: state.files.length, branch: state.worktree.branch })}
          </DialogDescription>
        </DialogHeader>
        <div className="grid gap-2 py-2">
          <Label htmlFor="worktree-commit-message">{t('commit.messageLabel')}</Label>
          <Textarea
            id="worktree-commit-message"
            value={message}
            onChange={(event) => setMessage(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
                void commit();
              }
            }}
            placeholder={t('commit.messagePlaceholder')}
            maxLength={MESSAGE_MAX_LENGTH}
            rows={4}
            disabled={busy}
            className="resize-none"
          />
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
          <Button onClick={() => void commit()} disabled={!trimmed || busy}>
            {busy ? t('commit.committing') : t('commit.confirm')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
