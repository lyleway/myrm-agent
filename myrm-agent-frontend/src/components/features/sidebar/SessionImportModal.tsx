'use client';

/**
 * Dialog that brings a conversation from another coding agent into a chat.
 *
 * [INPUT]
 * - open: boolean modal visibility state
 * - onOpenChange: (open: boolean) => void
 * - onImportSuccess?: (chatId: string) => void
 *
 * [OUTPUT]
 * - SessionImportModal: the conversations the agents on this computer saved, or a session file uploaded or pasted
 *
 * [POS]
 * Client UI for picking up a conversation where it was left. The tabs are decided before they are drawn: "On this
 * computer" only exists when the server says this connection may read the agents' saved conversations, and it is the
 * first tab when it does. Dual-theme compatible, no native emoji.
 */

import React, { useState } from 'react';
import { useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { Clipboard, FileCode2, HardDrive, Terminal, type LucideIcon } from 'lucide-react';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/primitives/dialog';
import { Skeleton } from '@/components/primitives/skeleton';
import { cn } from '@/lib/utils/classnameUtils';
import useChatStore from '@/store/useChatStore';
import { AgentSessionsPanel } from './session-import/AgentSessionsPanel';
import { ImportDoneCard, type ImportDone } from './session-import/ImportDoneCard';
import { TranscriptImportPanel } from './session-import/TranscriptImportPanel';
import { useSessionAgents } from './session-import/useSessionAgents';

type ImportTab = 'machine' | 'upload' | 'paste';

const TAB_ICONS: Record<ImportTab, LucideIcon> = { machine: HardDrive, upload: FileCode2, paste: Clipboard };
const TAB_LABELS = { machine: 'tabMachine', upload: 'tabUpload', paste: 'tabPaste' } as const;

interface ImportBodyProps {
  onClose: () => void;
  onImportSuccess?: (chatId: string) => void;
}

/** Mounted only while the dialog is open, so every opening asks the server again and starts from the first tab. */
function SessionImportBody({ onClose, onImportSuccess }: ImportBodyProps) {
  const t = useTranslations('chat.import');
  const router = useRouter();
  const { loading, agents } = useSessionAgents();
  const [chosen, setChosen] = useState<ImportTab | null>(null);
  const [done, setDone] = useState<ImportDone | null>(null);

  const tabs: ImportTab[] = agents.length > 0 ? ['machine', 'upload', 'paste'] : ['upload', 'paste'];
  const tab = chosen ?? tabs[0];

  const openChat = (chatId: string) => {
    router.push(`/${chatId}`);
    onClose();
    onImportSuccess?.(chatId);
  };

  /** Sends what follows straight to the agent that has the conversation, then opens the chat. */
  const continueWithAgent = (imported: ImportDone) => {
    if (imported.kind === 'saved') {
      useChatStore.getState().updateAgentConfig({ forceExternalAgent: imported.agent });
    }
    openChat(imported.chatId);
  };

  if (loading) {
    return (
      <div className="space-y-4 p-4 sm:p-6" aria-busy="true" data-testid="import-loading">
        <span className="sr-only">{t('sessionsLoading')}</span>
        <Skeleton className="h-10 rounded-xl" />
        <Skeleton className="h-48 rounded-xl" />
      </div>
    );
  }

  if (done !== null) {
    return (
      <div className="p-4 sm:p-6">
        <ImportDoneCard
          done={done}
          onOpen={() => openChat(done.chatId)}
          onContinue={() => continueWithAgent(done)}
          onAnother={() => setDone(null)}
        />
      </div>
    );
  }

  return (
    <div className="max-h-[calc(90dvh-6rem)] space-y-5 overflow-y-auto p-4 sm:p-6">
      <fieldset className="min-w-0">
        <legend className="sr-only">{t('tabsLabel')}</legend>
        <div className="flex rounded-xl border border-border/40 bg-muted/50 p-1 text-xs">
          {tabs.map((id) => {
            const Icon = TAB_ICONS[id];
            return (
              <button
                key={id}
                type="button"
                data-testid={`import-tab-${id}`}
                aria-pressed={tab === id}
                onClick={() => setChosen(id)}
                className={cn(
                  'flex min-h-9 flex-1 items-center justify-center gap-2 rounded-lg px-2 py-1.5 font-medium transition-colors duration-150',
                  tab === id
                    ? 'bg-background text-foreground ring-1 ring-border/60'
                    : 'text-muted-foreground hover:text-foreground',
                )}
              >
                <Icon className="h-3.5 w-3.5 shrink-0" />
                <span className="truncate">{t(TAB_LABELS[id])}</span>
              </button>
            );
          })}
        </div>
      </fieldset>

      {tab === 'machine' ? (
        <AgentSessionsPanel agents={agents} onImported={setDone} onOpen={openChat} />
      ) : (
        <TranscriptImportPanel mode={tab} onImported={setDone} onCancel={onClose} />
      )}
    </div>
  );
}

export interface SessionImportModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onImportSuccess?: (chatId: string) => void;
}

export const SessionImportModal: React.FC<SessionImportModalProps> = ({ open, onOpenChange, onImportSuccess }) => {
  const t = useTranslations('chat.import');
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        data-testid="session-import-modal"
        className="w-[92vw] max-w-xl overflow-hidden rounded-2xl border border-border/80 bg-background/95 p-0 backdrop-blur-md"
      >
        <DialogHeader className="border-b border-border/40 p-4 pb-4 pr-12 sm:p-6 sm:pr-14">
          <div className="flex items-center gap-3 text-left">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-primary/20 bg-primary/10 text-primary">
              <Terminal className="h-5 w-5" />
            </div>
            <div className="min-w-0">
              <DialogTitle className="text-lg font-semibold tracking-tight text-foreground">
                {t('modalTitle')}
              </DialogTitle>
              <DialogDescription className="mt-1 text-xs text-muted-foreground">{t('modalSubtitle')}</DialogDescription>
            </div>
          </div>
        </DialogHeader>
        <SessionImportBody onClose={() => onOpenChange(false)} onImportSuccess={onImportSuccess} />
      </DialogContent>
    </Dialog>
  );
};

export default SessionImportModal;
