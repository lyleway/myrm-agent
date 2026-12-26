'use client';

/**
 * KanbanExternalModeField — whether the external agent a new task is given asks before it acts or works on its own.
 *
 * [INPUT]
 * - ./useExternalAgentAutonomy (POS: what Full Autonomy leaves standing for the agent, or null when the choice means nothing)
 * - @/components/features/app-shell/confirm-dialog::ConfirmDialog (POS: 通用确认对话框)
 * - @/services/kanban::ExternalPermissionMode (POS: the two modes a task's agent can run under)
 *
 * [OUTPUT]
 * - Default export <KanbanExternalModeField /> — a controlled two-way select that renders nothing for an agent it cannot
 *   restrict.
 *
 * [POS]
 * The create form's only door to Full Autonomy. Asking first is the way back and needs no question; choosing Full
 * Autonomy opens a dialog that says what it means for this agent (it will not wait for the person, and what, if
 * anything, still limits it), and only its confirmation sets the mode, so the value never changes behind the person's back.
 */

import { useState } from 'react';
import { useTranslations } from 'next-intl';
import { ConfirmDialog } from '@/components/features/app-shell/confirm-dialog';
import type { ExternalPermissionMode } from '@/services/kanban';
import { COMPACT_FIELD_CLASS } from './kanban-styles';
import { useExternalAgentAskProof, useExternalAgentAutonomy } from './useExternalAgentAutonomy';

interface KanbanExternalModeFieldProps {
  /** The external agent the task is given. */
  agent: string;
  value: ExternalPermissionMode;
  onChange: (mode: ExternalPermissionMode) => void;
}

export default function KanbanExternalModeField({ agent, value, onChange }: KanbanExternalModeFieldProps) {
  const t = useTranslations('kanban');
  const limit = useExternalAgentAutonomy(agent);
  const asks = useExternalAgentAskProof(agent);
  const [confirming, setConfirming] = useState(false);
  if (limit === null) {
    return null;
  }
  const needsFullAutonomy = asks === false;

  return (
    <div className="space-y-0.5">
      <select
        value={value}
        onChange={(e) => (e.target.value === 'allow_all' ? setConfirming(true) : onChange('safe'))}
        aria-label={t('externalModeLabel')}
        data-testid="kanban-create-external-mode"
        className={COMPACT_FIELD_CLASS}
      >
        <option value="safe" disabled={needsFullAutonomy}>
          {t('externalModeSafe')}
        </option>
        <option value="allow_all">{t('externalModeAllowAll')}</option>
      </select>
      {needsFullAutonomy && value !== 'allow_all' && (
        <p className="text-[10px] text-warning" data-testid="kanban-create-external-mode-no-ask">
          {t('externalModeNoAsk')}
        </p>
      )}
      {value === 'allow_all' && (
        <p className="text-[10px] text-warning" data-testid="kanban-create-external-mode-hint">
          {t('externalModeActiveHint')}
        </p>
      )}
      <ConfirmDialog
        open={confirming}
        onOpenChange={setConfirming}
        variant="warning"
        title={t('externalModeConfirmTitle', { agent })}
        description={`${t('externalModeConfirmBody', { agent })}\n\n${t(`externalModeLimit.${limit}`, { agent })}`}
        confirmText={t('externalModeConfirmAction')}
        cancelText={t('externalModeConfirmCancel')}
        onConfirm={() => onChange('allow_all')}
      />
    </div>
  );
}
