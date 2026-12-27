'use client';

/**
 * [INPUT]
 * - A `[data-composer-dock]` element that is a direct child of the message column.
 *
 * [OUTPUT]
 * - ComposerClearanceSpacer: the filler at the end of the message list, as tall as the fixed composer plus a margin.
 *
 * [POS]
 * The composer floats over the page's bottom edge, so the list ends in a filler that keeps the last message
 * clear of it. The composer's height is not constant (options region, queued messages, attachments, a long draft),
 * so the filler follows it. The height is written straight to the element: a change in the composer's size must
 * not re-render a long conversation. The write waits one frame: the filler sits inside the column that other
 * observers watch, and resizing an ancestor of the observed composer from inside the observer's own callback is
 * what the browser reports as a ResizeObserver loop error. `className` carries the minimum height.
 */

import { useEffect, useRef, type RefObject } from 'react';

const COMPOSER_MARGIN_PX = 16;
const DOCK_HEIGHT_VAR = '--composer-dock-height';

interface ComposerClearanceSpacerProps {
  /** The message column that contains both this filler and the composer dock. */
  columnRef: RefObject<HTMLElement | null>;
  className: string;
}

export function ComposerClearanceSpacer({ columnRef, className }: ComposerClearanceSpacerProps) {
  const spacerRef = useRef<HTMLDivElement>(null);
  const frameRef = useRef(0);

  useEffect(() => {
    const spacer = spacerRef.current;
    const dock = columnRef.current?.querySelector<HTMLElement>(':scope > [data-composer-dock]');
    if (!spacer || !dock) {
      return;
    }
    const rootStyle = document.documentElement.style;
    // The dock is `position: fixed` above a safe-area offset; both are covered by the list's end and published
    // so floating scroll controls stay clear of the composer regardless of draft height.
    const syncHeight = () => {
      const bottomOffset = Number.parseFloat(getComputedStyle(dock).bottom) || 0;
      const dockTotal = Math.ceil(dock.offsetHeight + bottomOffset);
      spacer.style.height = `${dockTotal + COMPOSER_MARGIN_PX}px`;
      const dockHeightValue = `${dockTotal}px`;
      if (rootStyle.getPropertyValue(DOCK_HEIGHT_VAR) !== dockHeightValue) {
        rootStyle.setProperty(DOCK_HEIGHT_VAR, dockHeightValue);
      }
    };
    const observer = new ResizeObserver(() => {
      cancelAnimationFrame(frameRef.current);
      frameRef.current = requestAnimationFrame(syncHeight);
    });
    observer.observe(dock);
    syncHeight();
    return () => {
      observer.disconnect();
      cancelAnimationFrame(frameRef.current);
      rootStyle.removeProperty(DOCK_HEIGHT_VAR);
    };
  }, [columnRef]);

  return <div ref={spacerRef} className={className} />;
}
