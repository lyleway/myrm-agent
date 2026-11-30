'use client';

/**
 * [INPUT]
 * - folder: the folder the list is shown for, or null before one is chosen
 * - agent: the name the folder is asked for
 * - onConfirm: (folder: string) => void
 * - @/lib/desktopBridge::desktopBridge (POS: the native folder dialog on the desktop app)
 * - @/lib/directoryBrowseRecent (POS: the folders chosen before, kept on this device)
 *
 * [OUTPUT]
 * - AgentFolderField: a path box with the native folder dialog where there is one, and the folders chosen before
 *
 * [POS]
 * Some agents (those that speak ACP) list their conversations one folder at a time, so the list waits for a folder.
 * The server only accepts a full path, which is why the box says so and a chosen folder is remembered across opens.
 */

import { useId, useState } from 'react';
import { useTranslations } from 'next-intl';
import { FolderOpen } from 'lucide-react';
import { Button } from '@/components/primitives/button';
import { Input } from '@/components/primitives/input';
import { desktopBridge } from '@/lib/desktopBridge';
import {
  WORKSPACE_PICKER_RECENT_KEY,
  getRecentDirectoryPaths,
  rememberDirectoryPath,
  shortenHomePath,
} from '@/lib/directoryBrowseRecent';

export interface AgentFolderFieldProps {
  folder: string | null;
  agent: string;
  onConfirm: (folder: string) => void;
}

export function AgentFolderField({ folder, agent, onConfirm }: AgentFolderFieldProps) {
  const t = useTranslations('chat.import');
  const inputId = useId();
  const [draft, setDraft] = useState(folder ?? '');
  const [recent, setRecent] = useState(() => getRecentDirectoryPaths(WORKSPACE_PICKER_RECENT_KEY));

  const confirm = (path: string) => {
    const chosen = path.trim();
    if (!chosen) {
      return;
    }
    rememberDirectoryPath(WORKSPACE_PICKER_RECENT_KEY, chosen);
    setRecent(getRecentDirectoryPaths(WORKSPACE_PICKER_RECENT_KEY));
    setDraft(chosen);
    onConfirm(chosen);
  };

  const choose = async () => {
    const picked = await desktopBridge.openDirectoryPicker({
      title: t('folderChoose'),
      defaultPath: draft.trim() || undefined,
    });
    if (picked) {
      confirm(picked);
    }
  };

  return (
    <div className="space-y-2" data-testid="import-folder-field">
      <label htmlFor={inputId} className="block text-xs font-medium text-foreground">
        {t('folderLabel')}
      </label>
      <p className="text-xs text-muted-foreground">{t('folderHint', { agent })}</p>
      <div className="flex flex-col gap-2 sm:flex-row">
        <Input
          id={inputId}
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter') {
              event.preventDefault();
              confirm(draft);
            }
          }}
          placeholder={t('folderPlaceholder')}
          spellCheck={false}
          autoCapitalize="off"
          autoCorrect="off"
          className="h-10 flex-1 rounded-xl font-mono text-base md:text-xs"
        />
        <div className="flex gap-2">
          {desktopBridge.isDesktop() && (
            <Button type="button" variant="outline" className="h-10 flex-1 sm:flex-none" onClick={() => void choose()}>
              <FolderOpen />
              <span>{t('folderChoose')}</span>
            </Button>
          )}
          <Button
            type="button"
            data-testid="import-folder-show"
            className="h-10 flex-1 sm:flex-none"
            disabled={!draft.trim()}
            onClick={() => confirm(draft)}
          >
            {t('folderShow')}
          </Button>
        </div>
      </div>
      {recent.length > 0 && (
        <ul className="flex flex-wrap items-center gap-1.5" aria-label={t('folderRecent')}>
          {recent.map((path) => (
            <li key={path} className="max-w-full">
              <button
                type="button"
                title={path}
                onClick={() => confirm(path)}
                className="max-w-full truncate rounded-full border border-border/60 bg-muted/40 px-2.5 py-1 font-mono text-[11px] text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
              >
                {shortenHomePath(path)}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
