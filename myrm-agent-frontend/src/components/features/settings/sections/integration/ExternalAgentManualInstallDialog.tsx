'use client';

import { memo } from 'react';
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

import ExternalAgentCommandBox from './ExternalAgentCommandBox';

interface Props {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  backend: string;
  /** The command that installs the agent's CLI by hand. */
  command: string;
  /** The user says the install is done: the page looks for the CLI again. */
  onCheck: () => void;
}

/**
 * Where the server cannot install an agent for the user: the command that installs it by hand, with the steps around it.
 * Closing through "Check again" has the page look for the CLI again, so the install is noticed.
 */
const ExternalAgentManualInstallDialog = memo(({ open, onOpenChange, backend, command, onCheck }: Props) => {
  const t = useTranslations('settings.developer.externalAgents');

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t('manualInstallTitle', { backend })}</DialogTitle>
          <DialogDescription>{t('manualInstallDesc')}</DialogDescription>
        </DialogHeader>

        <div className="space-y-3">
          <ExternalAgentCommandBox command={command} />
          <ol className="list-decimal space-y-1 pl-5 text-sm text-muted-foreground">
            <li>{t('manualInstallStepNode')}</li>
            <li>{t('manualInstallStepRun')}</li>
            <li>{t('manualInstallStepCheck', { backend })}</li>
          </ol>
        </div>

        <DialogFooter>
          <Button
            size="sm"
            onClick={() => {
              onCheck();
              onOpenChange(false);
            }}
          >
            {t('terminalLoginCheck')}
          </Button>
          <Button variant="outline" size="sm" onClick={() => onOpenChange(false)}>
            {t('installClose')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
});
ExternalAgentManualInstallDialog.displayName = 'ExternalAgentManualInstallDialog';

export default ExternalAgentManualInstallDialog;
