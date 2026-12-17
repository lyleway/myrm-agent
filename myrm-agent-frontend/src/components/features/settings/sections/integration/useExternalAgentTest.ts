/**
 * [INPUT]
 * - @/lib/api::apiRequest (POS: the app's HTTP client)
 * - @/services/external-agents::ExternalAgentContract (POS: the server's catalog entry for each known agent)
 * - ./externalAgentModel::cleanAgent, envRowProblems, ExternalAgentDraft (POS: the rules that turn the form into a stored entry)
 *
 * [OUTPUT]
 * - useExternalAgentTest: whether a check is running, and the check of the entry being edited
 *
 * [POS]
 * The connection test of the external agent form. The server judges the entry as a turn would, so the check is sent
 * as the entry would be stored, and the verdict is said in words the page has for its reason.
 */

import { useCallback, useState } from 'react';
import { useTranslations } from 'next-intl';
import { toast } from 'sonner';

import { apiRequest } from '@/lib/api';
import type { ExternalAgentContract } from '@/services/external-agents';

import { cleanAgent, envRowProblems, type ExternalAgentDraft } from './externalAgentModel';

/** The server's verdict on an entry: `reason` says why it is not ready; the rest is what the check found. */
interface ExternalAgentTestVerdict {
  ok: boolean;
  message: string;
  reason?: string;
  agentVersion?: string;
  loginCommand?: string;
}

export function useExternalAgentTest(
  draft: ExternalAgentDraft,
  known: readonly ExternalAgentContract[],
  subscriptionLoginAllowed: boolean,
): { isTesting: boolean; runTest: () => Promise<void> } {
  const t = useTranslations('settings.developer.externalAgents');
  const [isTesting, setIsTesting] = useState(false);

  const runTest = useCallback(async () => {
    if (!draft.name.trim()) {
      toast.error(t('nameRequired'));
      return;
    }
    if (!draft.command.trim()) {
      toast.error(t('commandRequired'));
      return;
    }
    if (envRowProblems(draft.envRows).size > 0) {
      toast.error(t('envFixBeforeSave'));
      return;
    }

    setIsTesting(true);
    try {
      const verdict = await apiRequest<ExternalAgentTestVerdict>('/channels/manage/external-agents/test', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(cleanAgent(draft, known, subscriptionLoginAllowed)),
      });
      if (verdict.ok) {
        toast.success(verdict.agentVersion ? t('testReadyVersion', { version: verdict.agentVersion }) : t('testReady'));
        return;
      }
      const reasonKey = verdict.reason ? `testReasons.${verdict.reason}` : '';
      const title = reasonKey && t.has(reasonKey) ? t(reasonKey) : verdict.message;
      if (verdict.loginCommand) {
        toast.error(title, { description: t('testSignInHint', { command: verdict.loginCommand }) });
      } else {
        toast.error(title);
      }
    } catch {
      toast.error(t('testFailed'));
    } finally {
      setIsTesting(false);
    }
  }, [draft, known, subscriptionLoginAllowed, t]);

  return { isTesting, runTest };
}
