import { useCallback } from 'react';
import { toast } from 'sonner';
import { useTranslations } from 'next-intl';

import type { DropOf } from '@/lib/chat/dragPayload';

import { type DragHandlers, useDragKindZone } from './useDragKindZone';

export interface UseDragDropOptions {
  onFilesSelected: (files: File[]) => void;
  accept?: string[];
  maxFiles?: number;
  disabled?: boolean;
}

export interface UseDragDropReturn {
  isDragging: boolean;
  dragHandlers: DragHandlers;
}

const isFileTypeAccepted = (file: File, accept: string[] | undefined): boolean =>
  !accept ||
  accept.length === 0 ||
  accept.some((pattern) =>
    pattern.endsWith('/*') ? file.type.startsWith(pattern.slice(0, -1)) : file.type === pattern,
  );

/** A drop zone for local files, checking their count and type. Links and text dropped here are the zone's to refuse. */
export function useDragDrop(options: UseDragDropOptions): UseDragDropReturn {
  const { onFilesSelected, accept, maxFiles = 10, disabled = false } = options;
  const t = useTranslations('files');

  const handleDrop = useCallback(
    ({ files }: DropOf<'files'>) => {
      if (files.length > maxFiles) {
        toast.error(t('tooManyFiles', { max: maxFiles }));
        return;
      }

      const invalidFiles = files.filter((file) => !isFileTypeAccepted(file, accept));
      if (invalidFiles.length > 0) {
        const invalidTypes = invalidFiles.map((file) => file.type || 'unknown').join(', ');
        toast.error(t('invalidFileType', { types: invalidTypes }));
        return;
      }

      onFilesSelected(files);
    },
    [accept, maxFiles, onFilesSelected, t],
  );

  return useDragKindZone({ kind: 'files', disabled, onDrop: handleDrop });
}
