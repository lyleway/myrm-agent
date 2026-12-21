'use client';

import { useCallback } from 'react';

import type { DropOf } from '@/lib/chat/dragPayload';
import { focusMessageInput } from '@/lib/chat/focusMessageInput';
import { urlMentionReference } from '@/lib/chat/linkReference';
import useChatStore from '@/store/useChatStore';
import { type DragHandlers, useDragKindZone } from '@/hooks/ui/useDragKindZone';

export interface UseLinkComposerDropReturn {
  isLinkDragging: boolean;
  dragHandlers: DragHandlers;
}

/**
 * Turns links dropped on the composer into `url` references. It takes no `disabled`: the `@` menu and typed `@` tokens
 * cite while a turn runs or in fast mode, and a dropped link is the same citation (the files zone, which attaches, is
 * gated).
 */
export function useLinkComposerDrop(): UseLinkComposerDropReturn {
  const handleDrop = useCallback(({ links }: DropOf<'link'>) => {
    const { addMentionReference } = useChatStore.getState();
    for (const link of links) {
      addMentionReference(urlMentionReference(link));
    }
    focusMessageInput();
  }, []);

  const { isDragging, dragHandlers } = useDragKindZone({ kind: 'link', onDrop: handleDrop });
  return { isLinkDragging: isDragging, dragHandlers };
}
