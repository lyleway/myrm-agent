'use client';

/**
 * [INPUT]
 * - done: the conversation that was brought in
 * - onOpen / onContinue / onAnother: open its chat, open it and send what follows to the agent, start over
 *
 * [OUTPUT]
 * - ImportDone: what the card is told about a conversation that was brought in (from an agent or from a file)
 * - ImportDoneCard: says what was done and what can be done next
 *
 * [POS]
 * The end of an import. A conversation of an agent that can carry on (`continues`) offers two honest choices: open the chat
 * and talk to Myrm about it, or send what follows to the agent that has the whole conversation. Neither is picked for the
 * user. What the agent cannot continue (its folder is gone) says so instead of offering a button that would fail.
 */

import { useTranslations } from 'next-intl';
import { ArrowRight, CheckCircle2 } from 'lucide-react';
import { Button } from '@/components/primitives/button';

export type ImportDone =
  | { kind: 'saved'; title: string; chatId: string; agent: string; created: boolean; continues: boolean }
  | { kind: 'transcript'; title: string; chatId: string; rounds: number };

export interface ImportDoneCardProps {
  done: ImportDone;
  onOpen: () => void;
  onContinue: () => void;
  onAnother: () => void;
}

export function ImportDoneCard({ done, onOpen, onContinue, onAnother }: ImportDoneCardProps) {
  const t = useTranslations('chat.import');
  const continuing = done.kind === 'saved' && done.continues ? done.agent : null;

  return (
    <div data-testid="import-result-stats" className="space-y-4 rounded-2xl border border-primary/30 bg-card p-5">
      <div className="flex items-center gap-2.5 text-primary">
        <CheckCircle2 className="h-5 w-5 shrink-0" />
        <span className="text-sm font-semibold">{t('doneTitle')}</span>
      </div>

      <p className="truncate text-sm font-medium text-foreground" title={done.title}>
        {done.title}
      </p>

      <ul className="space-y-1 text-xs text-muted-foreground">
        {done.kind === 'transcript' ? (
          <li>{t('doneRounds', { count: done.rounds })}</li>
        ) : (
          <>
            {!done.created && <li>{t('doneExisting')}</li>}
            <li>{t(done.continues ? 'doneContinues' : 'doneHistoryOnly', { agent: done.agent })}</li>
          </>
        )}
        {(done.kind === 'transcript' || done.created) && <li>{t('doneScrubbed')}</li>}
      </ul>

      {continuing !== null && (
        <p className="text-xs text-muted-foreground">{t('continueNote', { agent: continuing })}</p>
      )}

      <div className="flex flex-wrap justify-end gap-2">
        <Button type="button" variant="outline" size="sm" onClick={onAnother}>
          {t('importAnother')}
        </Button>
        <Button
          type="button"
          variant={continuing === null ? 'default' : 'outline'}
          size="sm"
          data-testid="import-resume-btn"
          onClick={onOpen}
        >
          <span>{t('openChat')}</span>
          {continuing === null && <ArrowRight />}
        </Button>
        {continuing !== null && (
          <Button type="button" size="sm" data-testid="import-continue-btn" onClick={onContinue}>
            <span>{t('continueWith', { agent: continuing })}</span>
            <ArrowRight />
          </Button>
        )}
      </div>
    </div>
  );
}
