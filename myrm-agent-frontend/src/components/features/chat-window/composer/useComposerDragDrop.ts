/**
 * [INPUT]
 * - @/hooks/ui/useDragDrop::useDragDrop (POS: 本地文件拖放)
 * - @/hooks/chat/usePriorChatComposerDrop::usePriorChatComposerDrop (POS: 把历史会话拖进输入区)
 * - @/hooks/chat/useLinkComposerDrop::useLinkComposerDrop (POS: 把链接拖进输入区)
 * - @/hooks/message-input/useDesktopFolderDrop::useDesktopFolderDrop (POS: 桌面端把文件夹拖进输入区)
 *
 * [OUTPUT]
 * - useComposerDragDrop: 四类拖放来源合并后的事件处理器与正在拖的类别。
 * - MAX_DROPPED_FILES: 一次最多放进输入区的文件数（浮层文案引用同一个数）。
 *
 * [POS]
 * 输入区接受四类拖放：本地文件、历史会话、链接、桌面端文件夹。前三类挂在表单的拖放事件上，各自只认领自己的载荷
 * （没人认领的事件由 `useDragKindZone` 放行或取消），第四类来自 Tauri 的原生拖放事件，不经过表单；四者共用一个
 * 「正在拖放」覆盖层，所以在这里合并成一个出口，并报告正在拖的是哪一类。
 */
import { useMemo } from 'react';

import { useLinkComposerDrop } from '@/hooks/chat/useLinkComposerDrop';
import { usePriorChatComposerDrop } from '@/hooks/chat/usePriorChatComposerDrop';
import { useDesktopFolderDrop } from '@/hooks/message-input/useDesktopFolderDrop';
import { useDragDrop } from '@/hooks/ui/useDragDrop';
import type { DragHandlers } from '@/hooks/ui/useDragKindZone';
import type { DragKind } from '@/lib/chat/dragPayload';

const ACCEPTED_DROP_TYPES = [
  'image/*',
  'video/*',
  'audio/*',
  'application/pdf',
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  'application/vnd.ms-excel',
  'application/vnd.openxmlformats-officedocument.presentationml.presentation',
  'application/vnd.ms-powerpoint',
  'text/csv',
  'text/plain',
  'text/markdown',
  'application/json',
];
export const MAX_DROPPED_FILES = 20;

interface UseComposerDragDropOptions {
  disabled: boolean;
  onFilesSelected: (files: File[]) => void | Promise<void>;
}

export interface ComposerDragDrop {
  dragHandlers: DragHandlers;
  /** What is being dragged over the composer, or null: the overlay words itself by it. */
  dragKind: DragKind | null;
}

export function useComposerDragDrop({ disabled, onFilesSelected }: UseComposerDragDropOptions): ComposerDragDrop {
  const { isDragging: isFileDragging, dragHandlers: fileDragHandlers } = useDragDrop({
    onFilesSelected: (selectedFiles) => {
      void onFilesSelected(selectedFiles);
    },
    accept: ACCEPTED_DROP_TYPES,
    maxFiles: MAX_DROPPED_FILES,
    disabled,
  });
  const { isSessionDragging, dragHandlers: sessionDragHandlers } = usePriorChatComposerDrop({ disabled });
  const { isLinkDragging, dragHandlers: linkDragHandlers } = useLinkComposerDrop();
  const { isDraggingOver: isDesktopFolderDragging } = useDesktopFolderDrop({ disabled });

  // Every zone sees every event and acts only on its own kind; the link zone goes last so its drop effect stands.
  const dragHandlers = useMemo<DragHandlers>(
    () => ({
      onDragEnter: (event) => {
        fileDragHandlers.onDragEnter(event);
        sessionDragHandlers.onDragEnter(event);
        linkDragHandlers.onDragEnter(event);
      },
      onDragOver: (event) => {
        fileDragHandlers.onDragOver(event);
        sessionDragHandlers.onDragOver(event);
        linkDragHandlers.onDragOver(event);
      },
      onDragLeave: (event) => {
        fileDragHandlers.onDragLeave(event);
        sessionDragHandlers.onDragLeave(event);
        linkDragHandlers.onDragLeave(event);
      },
      onDrop: (event) => {
        fileDragHandlers.onDrop(event);
        sessionDragHandlers.onDrop(event);
        linkDragHandlers.onDrop(event);
      },
    }),
    [fileDragHandlers, sessionDragHandlers, linkDragHandlers],
  );

  // A drag that fits two zones (a link with a stub file) shows the one a drop would act on.
  let dragKind: DragKind | null = null;
  if (isSessionDragging) {
    dragKind = 'session';
  } else if (isLinkDragging) {
    dragKind = 'link';
  } else if (isFileDragging || isDesktopFolderDragging) {
    dragKind = 'files';
  }

  return { dragHandlers, dragKind };
}
