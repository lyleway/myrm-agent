'use client';

/**
 * [INPUT]
 * @/store/chat/types::Message (POS: Chat state and SSE event type definitions)
 * ./MemoryCitationsButton (POS: Chat message memory citation action)
 *
 * [OUTPUT]
 * MessageActionBar: Completed/streaming assistant message actions.
 *
 * [POS]
 * Chat assistant message action surface. It keeps AssistantMessage focused on message layout and rendering.
 */

import { type RefObject, useMemo } from 'react';
import { AlertTriangle, Activity } from 'lucide-react';
import { useTranslations, useLocale } from 'next-intl';
import useChatStore from '@/store/useChatStore';
import { formatMessageTimestamp } from '@/lib/utils/timeUtils';
import Copy from '../message-actions/Copy';
import ExportMenu from '../message-actions/ExportMenu';
import MemoryFeedback from '../message-actions/MemoryFeedback';
import ReadAloud from '../message-actions/ReadAloud';
import RevertFiles from '../message-actions/RevertFiles';
import RegenerateMenu from '../message-actions/RegenerateMenu';
import SaveEvalCase from '../message-actions/SaveEvalCase';
import SiblingNav from '../message-actions/SiblingNav';
import SaveToMemoryButton from '../message-actions/SaveToMemoryButton';
import ExtractToSkillButton from '../message-actions/ExtractToSkillButton';
import SaveToWikiButton from '../message-actions/SaveToWikiButton';
import TokenUsageDisplay from './TokenUsageDisplay';
import ConsensusMetaDisplay from './ConsensusMetaDisplay';
import MemoryCitationsButton from './MemoryCitationsButton';
import TurnLoadedSkillsButton from './TurnLoadedSkillsButton';
import { ForkButton } from '../chat-window/ForkButton';
import type { Message } from '@/store/chat/types';

interface MessageActionBarProps {
  message: Message;
  messageIndex: number;
  loading: boolean;
  isLast: boolean;
  /** Regenerate acts on the latest turn only, so only that turn's answer offers it. */
  isLastTurnAnswer: boolean;
  chatId?: string;
  enableEvalLab: boolean;
  markdownRef: RefObject<HTMLDivElement | null>;
  onCancel: () => Promise<void>;
  onRegenerate: (instruction?: string) => Promise<boolean>;
}

export default function MessageActionBar({
  message,
  messageIndex,
  loading,
  isLast,
  isLastTurnAnswer,
  chatId,
  enableEvalLab,
  markdownRef,
  onCancel,
  onRegenerate,
}: MessageActionBarProps) {
  const t = useTranslations('chat');
  const locale = useLocale();
  const isStreaming = isLast && loading;
  const effectiveChatId = chatId || message.chatId;
  const setActiveSessionAnalyticsId = useChatStore((state) => state.setActiveSessionAnalyticsId);
  const setActiveSessionAnalyticsMessageId = useChatStore((state) => state.setActiveSessionAnalyticsMessageId);
  const timestamp = useMemo(
    () => (message.createdAt ? formatMessageTimestamp(message.createdAt, locale, t('dateGroup.yesterday')) : null),
    [message.createdAt, locale, t],
  );
  const hasEvidenceSources = (message.sources?.length ?? 0) > 0;
  const hasMemoryCitations = (message.citedMemoryIds?.length ?? 0) > 0 || (message.citedMemoryRefs?.length ?? 0) > 0;
  const hasTurnLoadedSkills = (message.turnLoadedSkills?.length ?? 0) > 0;
  const showEvidenceButton = hasEvidenceSources || hasMemoryCitations;

  return (
    <div className="flex flex-wrap items-center justify-between gap-y-1 w-full text-black dark:text-white py-4 sm:flex-nowrap sm:-mx-2">
      <div className="flex shrink-0 flex-row items-center space-x-1">
        {isStreaming && (
          <button
            onClick={onCancel}
            className="p-2 text-red-500 hover:bg-red-50 dark:hover:bg-red-900/20 rounded-full transition-colors"
            title={t('cancel_request')}
            aria-label={t('cancel_request')}
          >
            <AlertTriangle className="w-4 h-4" />
          </button>
        )}
        {!isStreaming && isLastTurnAnswer && <RegenerateMenu onRegenerate={onRegenerate} />}
        {!isStreaming && effectiveChatId && message.siblingGroupId && (message.siblingCount ?? 0) > 1 && (
          <SiblingNav
            chatId={effectiveChatId}
            siblingGroupId={message.siblingGroupId}
            siblingIndex={message.siblingIndex ?? 0}
            siblingCount={message.siblingCount ?? 0}
          />
        )}
        {!isStreaming && timestamp && (
          <span className="text-xs text-muted-foreground/60 ml-1 select-none" title={timestamp.title}>
            {timestamp.label}
          </span>
        )}
      </div>

      <div className="flex min-w-0 flex-wrap items-center justify-end gap-0.5 sm:flex-nowrap sm:gap-0 sm:space-x-1">
        {!isStreaming && showEvidenceButton && (
          <MemoryCitationsButton
            memoryIds={message.citedMemoryIds}
            references={message.citedMemoryRefs}
            sources={message.sources}
            degraded={message.memoryRetrievalDegraded}
            citationAudit={message.citationAudit}
          />
        )}
        {!isStreaming && hasTurnLoadedSkills && <TurnLoadedSkillsButton skills={message.turnLoadedSkills} />}
        {!isStreaming && effectiveChatId && (
          <RevertFiles chatId={effectiveChatId} messageId={message.requestMessageId || message.messageId} />
        )}
        {!isStreaming && message.citedMemoryIds && message.citedMemoryIds.length > 0 && (
          <MemoryFeedback memoryIds={message.citedMemoryIds} />
        )}
        {!isStreaming && <ReadAloud content={message.content} messageIndex={messageIndex} />}
        {!isStreaming && effectiveChatId && <ForkButton chatId={effectiveChatId} messageIndex={messageIndex} />}
        {!isStreaming && <SaveToMemoryButton message={message} />}
        {!isStreaming && <ExtractToSkillButton message={message} />}
        {!isStreaming && <SaveToWikiButton message={message} messageIndex={messageIndex} />}
        {!isStreaming && <Copy message={message} markdownRef={markdownRef} />}
        {!isStreaming && <ExportMenu message={message} markdownRef={markdownRef} />}
        {!isStreaming && enableEvalLab && effectiveChatId && <SaveEvalCase chatId={effectiveChatId} />}
        {!isStreaming && effectiveChatId && (
          <button
            type="button"
            onClick={() => {
              setActiveSessionAnalyticsMessageId(message.messageId);
              setActiveSessionAnalyticsId(effectiveChatId);
            }}
            className="p-2 text-black/70 dark:text-white/70 hover:bg-light-secondary dark:hover:bg-dark-secondary rounded-xl transition duration-200 hover:text-black dark:hover:text-white active:scale-95"
            title={t('performanceDiagnostics')}
            aria-label={t('performanceDiagnostics')}
          >
            <Activity className="w-4 h-4" />
          </button>
        )}
        {message.usage && (
          <TokenUsageDisplay
            chatId={effectiveChatId}
            messageId={message.messageId}
            usage={message.usage}
            tokenEconomics={message.tokenEconomics}
            costUsd={message.costUsd}
            costStatus={message.costStatus}
            cacheBreakReason={message.cacheBreakReason}
            cacheSuggestedActions={message.cacheSuggestedActions}
            modelName={message.modelName}
            routingTier={message.routingTier}
            routingReason={message.routingReason}
            privacyLevel={message.privacyLevel}
            privacyAction={message.privacyAction}
            privacyRoute={message.privacyRoute}
            contextBudget={message.contextBudget}
          />
        )}
        {message.consensusMeta && <ConsensusMetaDisplay meta={message.consensusMeta} />}
      </div>
    </div>
  );
}
