/**
 * [INPUT]
 * - @/lib/chat/dragPayload (POS: which drags a kind claims, what a drop carries)
 *
 * [OUTPUT]
 * - DragHandlers: The four drag event handlers a drop zone puts on its element.
 * - useDragKindZone: A drop zone for one kind of payload: its handlers, whether such a drag is over it, the drop callback.
 *
 * [POS]
 * The one place that decides what a drop zone does with a drag event. A zone claims only the kind of payload it takes:
 * it cancels, counts and reports those, and lets every other event through untouched so a zone of another kind (or the
 * browser) can take it. What no zone took is settled in `settleUnclaimed` by whoever sees it, in whatever order, so
 * the page never navigates to a dropped link or file while text still drops into a field.
 */

import { useCallback, useMemo, useRef, useState } from 'react';

import { type DragKind, type DropOf, claimsDrag, isDropOf, linkDropEffect, readDrop } from '@/lib/chat/dragPayload';

export interface DragHandlers {
  onDragEnter: (event: React.DragEvent) => void;
  onDragOver: (event: React.DragEvent) => void;
  onDragLeave: (event: React.DragEvent) => void;
  onDrop: (event: React.DragEvent) => void;
}

export interface DragKindZoneOptions<K extends DragKind> {
  kind: K;
  /** A disabled zone takes nothing: its drags are settled like any unclaimed one. */
  disabled?: boolean;
  /** Runs once for each drop whose content is this zone's kind. */
  onDrop: (content: DropOf<K>) => void;
}

export interface DragKindZone {
  isDragging: boolean;
  dragHandlers: DragHandlers;
}

const TEXT_INPUT_TYPES = new Set(['text', 'search', 'url', 'tel', 'email', 'password', 'number']);

function isTextField(target: EventTarget | null): boolean {
  if (target instanceof HTMLTextAreaElement) {
    return true;
  }
  if (target instanceof HTMLInputElement) {
    return TEXT_INPUT_TYPES.has(target.type);
  }
  return target instanceof HTMLElement && target.closest('[contenteditable]:not([contenteditable="false"])') !== null;
}

/** The pointer left the window: the leave events of the elements it passed over will not all arrive. */
const leftWindow = ({ clientX, clientY }: React.DragEvent): boolean =>
  clientX <= 0 || clientY <= 0 || clientX >= window.innerWidth || clientY >= window.innerHeight;

/**
 * Text dropped into a field is the browser's to insert, so such an event is left alone; anything else nobody took is
 * cancelled, or the browser opens the dropped link or file in the tab. A file over a field is not text, so it is
 * cancelled there too. An event another zone already cancelled is taken and stays as that zone left it.
 */
function settleUnclaimed(event: React.DragEvent): void {
  if (event.defaultPrevented) {
    return;
  }
  if (isTextField(event.target) && !claimsDrag('files', event.dataTransfer)) {
    return;
  }
  event.preventDefault();
  event.dataTransfer.dropEffect = 'none';
}

export function useDragKindZone<K extends DragKind>({
  kind,
  disabled = false,
  onDrop,
}: DragKindZoneOptions<K>): DragKindZone {
  const [isDragging, setIsDragging] = useState(false);
  // Enters minus leaves of this zone's own drags: nested elements fire a leave for the one the pointer just left.
  const depth = useRef(0);

  const handleDragEnter = useCallback(
    (event: React.DragEvent) => {
      if (disabled || !claimsDrag(kind, event.dataTransfer)) {
        settleUnclaimed(event);
        return;
      }
      event.preventDefault();
      event.stopPropagation();
      depth.current += 1;
      setIsDragging(true);
    },
    [disabled, kind],
  );

  const handleDragOver = useCallback(
    (event: React.DragEvent) => {
      if (disabled || !claimsDrag(kind, event.dataTransfer)) {
        settleUnclaimed(event);
        return;
      }
      event.preventDefault();
      event.stopPropagation();
      event.dataTransfer.dropEffect = kind === 'link' ? linkDropEffect(event.dataTransfer) : 'copy';
    },
    [disabled, kind],
  );

  // A leave cannot be cancelled and a disabled zone did not count the enter, so it only keeps the count straight.
  const handleDragLeave = useCallback(
    (event: React.DragEvent) => {
      if (!claimsDrag(kind, event.dataTransfer)) {
        return;
      }
      if (!disabled) {
        event.stopPropagation();
      }
      depth.current = leftWindow(event) ? 0 : Math.max(0, depth.current - 1);
      if (depth.current === 0) {
        setIsDragging(false);
      }
    },
    [disabled, kind],
  );

  const handleDrop = useCallback(
    (event: React.DragEvent) => {
      depth.current = 0;
      setIsDragging(false);
      if (disabled || !claimsDrag(kind, event.dataTransfer)) {
        settleUnclaimed(event);
        return;
      }
      event.preventDefault();
      event.stopPropagation();
      const content = readDrop(event.dataTransfer);
      if (isDropOf(content, kind)) {
        onDrop(content);
      }
    },
    [disabled, kind, onDrop],
  );

  const dragHandlers = useMemo<DragHandlers>(
    () => ({
      onDragEnter: handleDragEnter,
      onDragOver: handleDragOver,
      onDragLeave: handleDragLeave,
      onDrop: handleDrop,
    }),
    [handleDragEnter, handleDragOver, handleDragLeave, handleDrop],
  );

  return { isDragging: isDragging && !disabled, dragHandlers };
}
