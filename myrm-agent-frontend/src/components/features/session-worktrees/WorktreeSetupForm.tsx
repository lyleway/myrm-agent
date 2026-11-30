'use client';

/**
 * [INPUT]
 * - @/services/sessionWorktrees::getWorktreeSetup, saveWorktreeSetup (POS: how a new copy is prepared)
 * - @/hooks/session-worktrees/useWorktreeAction (POS: one request at a time, a failure said in the user's language)
 * - useTranslations from next-intl (namespace: 'sessionWorktrees')
 *
 * [OUTPUT]
 * - WorktreeSetupForm: The files to copy, the folders to link and the command to run in every new copy
 *
 * [POS]
 * A fresh copy has only what git tracks, so a project that needs its `.env` or its installed dependencies says here what to
 * bring along. The command is a shell line that runs as the user, so a connection the server does not trust with the machine's
 * own tools sees it read-only and saves the rest with the stored command unchanged.
 */

import { useCallback, useEffect, useState } from 'react';
import { useTranslations } from 'next-intl';
import { ChevronDown, ChevronRight, Loader2 } from 'lucide-react';
import { Button } from '@/components/primitives/button';
import { Input } from '@/components/primitives/input';
import { Label } from '@/components/primitives/label';
import { Textarea } from '@/components/primitives/textarea';
import { useWorktreeAction } from '@/hooks/session-worktrees/useWorktreeAction';
import { getWorktreeSetup, saveWorktreeSetup } from '@/services/sessionWorktrees';
import type { WorktreeSetup } from '@/services/sessionWorktreeTypes';

const COMMAND_MAX_LENGTH = 2000;

function lines(text: string): string[] {
  return text
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean);
}

export function WorktreeSetupForm() {
  const t = useTranslations('sessionWorktrees');
  const [open, setOpen] = useState(false);
  const [stored, setStored] = useState<WorktreeSetup | null>(null);
  const [copyFiles, setCopyFiles] = useState('');
  const [linkDirectories, setLinkDirectories] = useState('');
  const [command, setCommand] = useState('');
  const [loadFailed, setLoadFailed] = useState(false);
  const [saved, setSaved] = useState(false);
  const { busy, error, run } = useWorktreeAction();

  const show = useCallback((setup: WorktreeSetup) => {
    setStored(setup);
    setCopyFiles(setup.copyFiles.join('\n'));
    setLinkDirectories(setup.linkDirectories.join('\n'));
    setCommand(setup.command ?? '');
  }, []);

  useEffect(() => {
    if (!open || stored) {
      return undefined;
    }
    let cancelled = false;
    getWorktreeSetup()
      .then((setup) => {
        if (!cancelled) {
          show(setup);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setLoadFailed(true);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [open, stored, show]);

  // Opening again after a failed read asks again, so the failure is forgotten when the form opens.
  const toggle = () => {
    if (!open) {
      setLoadFailed(false);
    }
    setOpen(!open);
  };

  const commandLocked = stored?.commandUnavailable != null;
  const commandNote = () => {
    switch (stored?.commandUnavailable) {
      case 'deployment':
        return t('setup.commandHostedOnly');
      case 'remote':
        return t('setup.commandLocalOnly');
      default:
        return t('setup.commandHint');
    }
  };
  const save = async () => {
    if (!stored) {
      return;
    }
    setSaved(false);
    const result = await run(() =>
      saveWorktreeSetup({
        copyFiles: lines(copyFiles),
        linkDirectories: lines(linkDirectories),
        // A connection that may not set the command saves the stored one back, which the server accepts.
        command: commandLocked ? stored.command : command.trim() || null,
      }),
    );
    if (result) {
      show(result);
      setSaved(true);
    }
  };

  return (
    <section className="rounded-xl border border-border/60">
      <button
        type="button"
        onClick={toggle}
        aria-expanded={open}
        className="flex w-full items-center gap-2 p-3 text-left text-sm font-medium sm:px-4"
      >
        {open ? (
          <ChevronDown className="size-4" aria-hidden="true" />
        ) : (
          <ChevronRight className="size-4" aria-hidden="true" />
        )}
        {t('setup.title')}
      </button>

      {open ? (
        <div className="grid gap-3 border-t border-border/40 p-3 sm:p-4">
          <p className="text-xs text-muted-foreground">{t('setup.description')}</p>
          {!stored && !loadFailed ? (
            <output className="flex items-center gap-2 text-xs text-muted-foreground">
              <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
              {t('setup.loading')}
            </output>
          ) : null}
          {loadFailed ? <p className="text-xs text-destructive-text">{t('setup.loadFailed')}</p> : null}
          {stored ? (
            <>
              <div className="grid gap-1.5">
                <Label htmlFor="worktree-setup-copy">{t('setup.copyLabel')}</Label>
                <Textarea
                  id="worktree-setup-copy"
                  value={copyFiles}
                  onChange={(event) => setCopyFiles(event.target.value)}
                  placeholder={t('setup.copyPlaceholder')}
                  rows={3}
                  disabled={busy}
                  className="resize-none font-mono text-xs"
                />
                <p className="text-[11px] text-muted-foreground">{t('setup.copyHint')}</p>
              </div>
              <div className="grid gap-1.5">
                <Label htmlFor="worktree-setup-link">{t('setup.linkLabel')}</Label>
                <Textarea
                  id="worktree-setup-link"
                  value={linkDirectories}
                  onChange={(event) => setLinkDirectories(event.target.value)}
                  placeholder={t('setup.linkPlaceholder')}
                  rows={3}
                  disabled={busy}
                  className="resize-none font-mono text-xs"
                />
                <p className="text-[11px] text-muted-foreground">{t('setup.linkHint')}</p>
              </div>
              <div className="grid gap-1.5">
                <Label htmlFor="worktree-setup-command">{t('setup.commandLabel')}</Label>
                <Input
                  id="worktree-setup-command"
                  value={command}
                  onChange={(event) => setCommand(event.target.value)}
                  placeholder={t('setup.commandPlaceholder')}
                  maxLength={COMMAND_MAX_LENGTH}
                  disabled={busy || commandLocked}
                  className="font-mono text-xs"
                />
                <p className="text-[11px] text-muted-foreground">{commandNote()}</p>
              </div>
              {error ? (
                <p role="alert" className="text-xs text-destructive-text">
                  {error}
                </p>
              ) : null}
              <div className="flex items-center gap-3">
                <Button size="sm" onClick={() => void save()} disabled={busy}>
                  {busy ? t('setup.saving') : t('setup.save')}
                </Button>
                {saved ? <output className="text-xs text-muted-foreground">{t('setup.saved')}</output> : null}
              </div>
            </>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
