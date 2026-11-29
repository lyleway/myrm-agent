'use client';

/**
 * [INPUT]
 * - sessions / showFolder / importing / hasMore / loadingMore / failure: what the list shows
 * - onImport / onOpen / onMore / onRetry: what a row, the end of the list and a failed page ask for
 * - @/lib/utils/relativeTime::formatRelativeTime (POS: locale-aware "x minutes ago")
 * - ./useSessionFailureText (POS: the sentence for a failure)
 *
 * [OUTPUT]
 * - SavedSessionList: the conversations an agent saved, each with the one thing that can be done with it
 *
 * [POS]
 * A conversation is either brought in (Import), already a chat of Myrm (Open: opening it beats importing it twice), or
 * continued by a kanban task (named, not offered: a second owner would split it). While one is being brought in the
 * others wait, so two requests never race for the same agent.
 */

import { useLocale, useTranslations } from 'next-intl';
import { Loader2 } from 'lucide-react';
import { Button } from '@/components/primitives/button';
import { shortenHomePath } from '@/lib/directoryBrowseRecent';
import { formatRelativeTime } from '@/lib/utils/relativeTime';
import type { SavedSession, SessionFailure } from '@/services/agentSessionTypes';
import { useSessionFailureText } from './useSessionFailureText';

export interface SavedSessionListProps {
  sessions: SavedSession[];
  /** Show the folder each conversation ran in; a list asked for one folder already says it. */
  showFolder: boolean;
  /** The id of the conversation being brought in, if one is. */
  importing: string | null;
  hasMore: boolean;
  loadingMore: boolean;
  /** Why the page after the last one could not be read. */
  failure: SessionFailure | null;
  onImport: (session: SavedSession) => void;
  onOpen: (chatId: string) => void;
  onMore: () => void;
  onRetry: () => void;
}

interface RowProps {
  session: SavedSession;
  showFolder: boolean;
  importing: string | null;
  onImport: (session: SavedSession) => void;
  onOpen: (chatId: string) => void;
}

function SavedSessionRow({ session, showFolder, importing, onImport, onOpen }: RowProps) {
  const t = useTranslations('chat.import');
  const locale = useLocale();
  const failureText = useSessionFailureText();
  const { chatId, taskId } = session;
  const title = session.title.trim() || t('sessionUntitled');
  const when = session.updatedAt ?? session.createdAt;

  return (
    <li
      data-testid="import-session-row"
      className="flex items-center gap-3 rounded-xl border border-border/50 bg-card/60 px-3 py-2.5"
    >
      <div className="min-w-0 flex-1">
        <p className="truncate text-sm font-medium text-foreground" title={title}>
          {title}
        </p>
        <p className="mt-0.5 flex min-w-0 items-center gap-1.5 text-xs text-muted-foreground">
          {when !== null && (
            <span className="shrink-0">{formatRelativeTime(new Date(when * 1000).toISOString(), locale)}</span>
          )}
          {showFolder && session.cwd && (
            <>
              <span aria-hidden="true">·</span>
              <span className="truncate font-mono" title={session.cwd}>
                {shortenHomePath(session.cwd)}
              </span>
            </>
          )}
        </p>
      </div>
      {chatId !== null ? (
        <Button
          type="button"
          variant="outline"
          size="sm"
          aria-label={t('sessionOpenAria', { title })}
          onClick={() => onOpen(chatId)}
        >
          {t('sessionOpen')}
        </Button>
      ) : taskId !== null ? (
        <span className="shrink-0 text-xs text-muted-foreground" title={failureText('in_use_by_task')}>
          {t('sessionInTask')}
        </span>
      ) : (
        <Button
          type="button"
          size="sm"
          data-testid="import-saved-session-btn"
          aria-label={t('sessionImportAria', { title })}
          disabled={importing !== null}
          onClick={() => onImport(session)}
        >
          {importing === session.sessionId && <Loader2 className="animate-spin" />}
          {t('sessionImport')}
        </Button>
      )}
    </li>
  );
}

export function SavedSessionList({
  sessions,
  showFolder,
  importing,
  hasMore,
  loadingMore,
  failure,
  onImport,
  onOpen,
  onMore,
  onRetry,
}: SavedSessionListProps) {
  const t = useTranslations('chat.import');
  const failureText = useSessionFailureText();

  return (
    <div className="space-y-2">
      <ul aria-label={t('sessionsLabel')} className="max-h-[min(22rem,45vh)] space-y-2 overflow-y-auto pr-1">
        {sessions.map((session) => (
          <SavedSessionRow
            key={session.sessionId}
            session={session}
            showFolder={showFolder}
            importing={importing}
            onImport={onImport}
            onOpen={onOpen}
          />
        ))}
      </ul>
      {failure !== null && (
        <div className="flex items-center justify-between gap-3" role="alert">
          <p className="text-xs text-destructive-text">{failureText(failure)}</p>
          <Button type="button" variant="outline" size="sm" onClick={onRetry}>
            {t('sessionsRetry')}
          </Button>
        </div>
      )}
      {hasMore && failure === null && (
        <Button
          type="button"
          variant="outline"
          size="sm"
          className="w-full"
          data-testid="import-sessions-more"
          disabled={loadingMore}
          onClick={onMore}
        >
          {loadingMore && <Loader2 className="animate-spin" />}
          {t('sessionsMore')}
        </Button>
      )}
    </div>
  );
}
