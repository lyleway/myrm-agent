'use client';

import { memo } from 'react';
import { useTranslations } from 'next-intl';

import { ToggleGroup, ToggleGroupItem } from '@/components/primitives/toggle-group';
import type { ExternalAgentShell } from '@/services/external-agents';

import ExternalAgentCommandBox from './ExternalAgentCommandBox';

export const SHELL_ORDER: readonly ExternalAgentShell[] = ['posix', 'powershell', 'cmd'];
const SHELL_LABEL_KEY = {
  posix: 'shellPosix',
  powershell: 'shellPowershell',
  cmd: 'shellCmd',
} as const satisfies Record<ExternalAgentShell, string>;

interface Props {
  /** The shells that can spell the command, in the order they are offered. */
  shells: readonly ExternalAgentShell[];
  shell: ExternalAgentShell;
  command: string;
  onPickShell: (shell: ExternalAgentShell) => void;
  /** Variables set in PowerShell or cmd stay for the whole window; a POSIX shell sets them for the one command only. */
  windowNote: boolean;
}

/**
 * The official login command of an agent, spelled for the user's shell, with the steps to run it in a terminal of their
 * own. This is what the login dialog shows where the app has no terminal of its own to offer, or when the user prefers theirs.
 */
const ExternalAgentLoginCommand = memo(({ shells, shell, command, onPickShell, windowNote }: Props) => {
  const t = useTranslations('settings.developer.externalAgents');

  return (
    <>
      {shells.length > 1 && (
        <ToggleGroup
          type="single"
          value={shell}
          onValueChange={(value) => value && onPickShell(value as ExternalAgentShell)}
          aria-label={t('terminalLoginShell')}
          className="flex-wrap justify-start gap-0.5 rounded-xl border border-border bg-muted/30 p-0.5"
        >
          {shells.map((option) => (
            <ToggleGroupItem
              key={option}
              value={option}
              className="h-7 rounded-lg px-3 text-xs data-[state=on]:bg-background data-[state=on]:text-foreground"
            >
              {t(SHELL_LABEL_KEY[option])}
            </ToggleGroupItem>
          ))}
        </ToggleGroup>
      )}

      <ExternalAgentCommandBox command={command} />

      <ol className="list-decimal space-y-1 pl-5 text-sm text-muted-foreground">
        <li>{t('terminalLoginStepRun')}</li>
        <li>{t('terminalLoginStepFinish')}</li>
      </ol>
      {windowNote && <p className="text-xs text-muted-foreground">{t('terminalLoginWindowNote')}</p>}
    </>
  );
});
ExternalAgentLoginCommand.displayName = 'ExternalAgentLoginCommand';

export default ExternalAgentLoginCommand;
