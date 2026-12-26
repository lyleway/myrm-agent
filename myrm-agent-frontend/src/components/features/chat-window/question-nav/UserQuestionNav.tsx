/**
 * [INPUT]
 * - onJumpToMessageIndex: (index: number, messageId: string) => void
 * - className?: string
 * - visible?: boolean
 *
 * [OUTPUT]
 * - UserQuestionNav: Floating capsule toolbar for fast question jumping & outline toggling
 *
 * [POS]
 * Floating question anchor navigator for long chat sessions (Item 43 P0).
 * Strictly under 220 lines. Zero `any`.
 */

'use client';

import React from 'react';
import { ChevronUp, ChevronDown, ListOrdered } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/components/primitives/tooltip';
import { useUserQuestionNavStore } from './useUserQuestionNavStore';
import type { UserQuestionAnchor } from './userQuestionNavTypes';

interface UserQuestionNavProps {
  onJumpToMessageIndex: (index: number, messageId: string) => void;
  className?: string;
  visible?: boolean;
}

export const UserQuestionNav: React.FC<UserQuestionNavProps> = ({
  onJumpToMessageIndex,
  className = '',
  visible = true,
}) => {
  const t = useTranslations('questionNav');
  const {
    questions,
    currentIndex,
    setCurrentIndex,
    setOutlineOpen,
    getPreviousQuestion,
    getNextQuestion,
  } = useUserQuestionNavStore();

  if (!visible || questions.length <= 1) {
    return null;
  }

  const prevQuestion: UserQuestionAnchor | null = getPreviousQuestion();
  const nextQuestion: UserQuestionAnchor | null = getNextQuestion();

  const handleJumpPrev = () => {
    if (prevQuestion) {
      setCurrentIndex(currentIndex - 1);
      onJumpToMessageIndex(prevQuestion.messageIndex, prevQuestion.messageId);
    }
  };

  const handleJumpNext = () => {
    if (nextQuestion) {
      setCurrentIndex(currentIndex + 1);
      onJumpToMessageIndex(nextQuestion.messageIndex, nextQuestion.messageId);
    }
  };

  return (
    <TooltipProvider delayDuration={150}>
      <aside
        aria-label={t('hudAria')}
        className={`fixed left-4 sm:left-[calc(50%+var(--main-padding-left,0px)/2)] sm:-translate-x-1/2 z-40 flex h-8 items-center gap-0.5 rounded-full border border-border/70 bg-background/95 px-1 py-0.5 shadow-sm ${className}`}
        style={{ bottom: 'calc(var(--composer-dock-height, 14rem) + 0.5rem)' }}
      >
        {/* Previous Question Jump Button */}
        <Tooltip>
          <TooltipTrigger asChild>
            <button
              type="button"
              onClick={handleJumpPrev}
              disabled={!prevQuestion}
              aria-label={t('prevQuestionAria')}
              className={`flex h-7 w-7 items-center justify-center rounded-full transition-colors ${
                prevQuestion
                  ? 'text-muted-foreground hover:bg-muted hover:text-foreground'
                  : 'cursor-not-allowed text-muted-foreground/35'
              }`}
            >
              <ChevronUp className="h-4 w-4" />
            </button>
          </TooltipTrigger>
          <TooltipContent side="top" className="max-w-64 p-2 text-xs">
            <p className="font-semibold">{t('prevQuestionTitle')}</p>
            {prevQuestion ? (
              <p className="mt-0.5 text-muted-foreground line-clamp-2">{prevQuestion.summary}</p>
            ) : (
              <p className="mt-0.5 text-muted-foreground/80">{t('alreadyAtFirst')}</p>
            )}
          </TooltipContent>
        </Tooltip>

        {/* Question Counter / Outline Drawer Toggle */}
        <Tooltip>
          <TooltipTrigger asChild>
            <button
              type="button"
              onClick={() => setOutlineOpen(true)}
              aria-label={t('openOutlineAria')}
              className="flex h-7 items-center gap-1 rounded-full px-2 text-[11px] font-medium tabular-nums text-foreground hover:bg-muted transition-colors"
            >
              <ListOrdered className="h-3 w-3 shrink-0 text-muted-foreground" />
              <span>
                {currentIndex + 1}/{questions.length}
              </span>
            </button>
          </TooltipTrigger>
          <TooltipContent side="top" className="p-2 text-xs">
            <p className="font-semibold">{t('openOutlineTooltip')}</p>
            <p className="text-[11px] text-muted-foreground">{t('openOutlineDesc')}</p>
          </TooltipContent>
        </Tooltip>

        {/* Next Question Jump Button */}
        <Tooltip>
          <TooltipTrigger asChild>
            <button
              type="button"
              onClick={handleJumpNext}
              disabled={!nextQuestion}
              aria-label={t('nextQuestionAria')}
              className={`flex h-7 w-7 items-center justify-center rounded-full transition-colors ${
                nextQuestion
                  ? 'text-muted-foreground hover:bg-muted hover:text-foreground'
                  : 'cursor-not-allowed text-muted-foreground/35'
              }`}
            >
              <ChevronDown className="h-4 w-4" />
            </button>
          </TooltipTrigger>
          <TooltipContent side="top" className="max-w-64 p-2 text-xs">
            <p className="font-semibold">{t('nextQuestionTitle')}</p>
            {nextQuestion ? (
              <p className="mt-0.5 text-muted-foreground line-clamp-2">{nextQuestion.summary}</p>
            ) : (
              <p className="mt-0.5 text-muted-foreground/80">{t('alreadyAtLast')}</p>
            )}
          </TooltipContent>
        </Tooltip>
      </aside>
    </TooltipProvider>
  );
};

export default UserQuestionNav;
