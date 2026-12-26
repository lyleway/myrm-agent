/**
 * [INPUT]
 * - onJumpToMessageIndex: (index: number, messageId: string) => void
 * - onClose?: () => void
 *
 * [OUTPUT]
 * - UserQuestionOutlineDrawer: Drawer / popover outlining all user prompts in the session with direct anchors
 *
 * [POS]
 * Question outline drawer component for fast navigation (Item 43 P0).
 * Strictly under 200 lines. Zero `any`.
 */

'use client';

import React, { useCallback, useEffect } from 'react';
import { ListOrdered, X, ArrowRight, MessageSquare } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { useUserQuestionNavStore } from './useUserQuestionNavStore';

interface UserQuestionOutlineDrawerProps {
  onJumpToMessageIndex: (index: number, messageId: string) => void;
  onClose?: () => void;
}

export const UserQuestionOutlineDrawer: React.FC<UserQuestionOutlineDrawerProps> = ({
  onJumpToMessageIndex,
  onClose,
}) => {
  const t = useTranslations('questionNav');
  const {
    questions,
    currentIndex,
    isOutlineOpen,
    setOutlineOpen,
    setCurrentIndex,
  } = useUserQuestionNavStore();

  const handleClose = useCallback(() => {
    setOutlineOpen(false);
    if (onClose) {
      onClose();
    }
  }, [setOutlineOpen, onClose]);

  useEffect(() => {
    if (!isOutlineOpen) {
      return;
    }
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        handleClose();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [isOutlineOpen, handleClose]);

  if (!isOutlineOpen) {
    return null;
  }

  const handleSelectQuestion = (index: number, messageId: string) => {
    setCurrentIndex(index);
    onJumpToMessageIndex(questions[index].messageIndex, messageId);
    setOutlineOpen(false);
    if (onClose) {
      onClose();
    }
  };

  return (
    <dialog
      open
      aria-labelledby="question-outline-title"
      className="fixed inset-0 z-50 flex h-full w-full max-h-none max-w-none items-center justify-end bg-transparent p-0 m-0 border-none"
    >
      <div className="fixed inset-0 bg-black/45" role="presentation" onClick={handleClose} />
      <div className="relative z-10 flex h-full w-full max-w-md flex-col border-l border-border bg-background shadow-xl">
        {/* Header */}
        <header className="flex h-14 items-center justify-between border-b border-border px-5">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-primary/10 text-primary">
              <ListOrdered className="h-4 w-4" />
            </div>
            <div>
              <h2 id="question-outline-title" className="text-sm font-semibold text-foreground">
                {t('outlineDrawerTitle')}
              </h2>
              <span className="text-[11px] text-muted-foreground">
                {t('outlineDrawerSubtitle', { count: questions.length })}
              </span>
            </div>
          </div>
          <button
            type="button"
            onClick={handleClose}
            aria-label={t('closeDrawer')}
            className="rounded-lg p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground transition-colors"
          >
            <X className="h-4 w-4" />
          </button>
        </header>

        {/* Outline Question List */}
        <div className="flex-1 overflow-y-auto p-4 flex flex-col gap-2">
          {questions.length === 0 ? (
            <div className="flex h-40 flex-col items-center justify-center text-xs text-muted-foreground">
              <MessageSquare className="h-8 w-8 stroke-1 text-muted-foreground/50 mb-2" />
              <span>{t('noQuestionsYet')}</span>
            </div>
          ) : (
            questions.map((q, idx) => {
              const isCurrent = idx === currentIndex;
              return (
                <button
                  key={q.messageId}
                  type="button"
                  onClick={() => handleSelectQuestion(idx, q.messageId)}
                  className={`group flex items-start gap-3 rounded-xl border p-3 text-left transition-colors ${
                    isCurrent
                      ? 'border-primary/50 bg-primary/10'
                      : 'border-border bg-card hover:border-border/80 hover:bg-muted/50'
                  }`}
                >
                  <div
                    className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-xs font-semibold tabular-nums ${
                      isCurrent ? 'bg-primary text-primary-foreground' : 'bg-muted text-muted-foreground'
                    }`}
                  >
                    {q.questionNumber}
                  </div>
                  <div className="flex flex-col flex-1 min-w-0">
                    <p
                      className={`text-xs font-medium leading-relaxed line-clamp-2 ${
                        isCurrent ? 'text-foreground' : 'text-foreground/90'
                      }`}
                    >
                      {q.summary}
                    </p>
                    <div className="flex items-center gap-2 mt-1 text-[10px] text-muted-foreground">
                      <span>{t('roundLabel', { num: q.questionNumber })}</span>
                    </div>
                  </div>
                  <ArrowRight
                    className={`h-4 w-4 shrink-0 transition-transform group-hover:translate-x-0.5 ${
                      isCurrent ? 'text-primary' : 'text-muted-foreground/50'
                    }`}
                  />
                </button>
              );
            })
          )}
        </div>
      </div>
    </dialog>
  );
};

export default UserQuestionOutlineDrawer;
