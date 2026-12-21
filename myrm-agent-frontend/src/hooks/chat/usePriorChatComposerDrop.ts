'use client';

import { useCallback } from 'react';
import { useTranslations } from 'next-intl';
import { toast } from 'sonner';

import type { DropOf } from '@/lib/chat/dragPayload';
import { focusMessageInput } from '@/lib/chat/focusMessageInput';
import { buildPriorChatMention, decodePriorChatDragPayload } from '@/lib/chat/priorChatDrag';
import useChatStore from '@/store/useChatStore';
import { type DragHandlers, useDragKindZone } from '@/hooks/ui/useDragKindZone';

export interface UsePriorChatComposerDropOptions {
  disabled?: boolean;
}

export interface UsePriorChatComposerDropReturn {
  isSessionDragging: boolean;
  dragHandlers: DragHandlers;
}

export function usePriorChatComposerDrop(
  options: UsePriorChatComposerDropOptions = {},
): UsePriorChatComposerDropReturn {
  const { disabled = false } = options;
  const tSearch = useTranslations('search');

  const handleDrop = useCallback(
    ({ raw }: DropOf<'session'>) => {
      const payload = decodePriorChatDragPayload(raw);
      if (!payload) {
        return;
      }

      const composerChatId = useChatStore.getState().chatId;
      if (composerChatId && composerChatId === payload.chatId) {
        toast.info(tSearch('citeSameChat'));
        return;
      }

      useChatStore.getState().addMentionReference(buildPriorChatMention(payload));
      focusMessageInput();
    },
    [tSearch],
  );

  const { isDragging, dragHandlers } = useDragKindZone({ kind: 'session', disabled, onDrop: handleDrop });
  return { isSessionDragging: isDragging, dragHandlers };
}
