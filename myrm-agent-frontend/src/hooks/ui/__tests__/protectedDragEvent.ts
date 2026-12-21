/**
 * [INPUT]
 * - @/lib/chat/priorChatDrag::PRIOR_CHAT_DRAG_MIME (POS: the session drag's MIME)
 *
 * [OUTPUT]
 * - protectedDragEvent: A drag event as a browser delivers it in protected mode, with spies on what a handler may call.
 * - filesDrag / linkDrag / textDrag / sessionDrag / imageFileDrag / stubFileLinkDrag: Payloads of the drags the composer meets.
 *
 * [POS]
 * Test double for drag zones. A browser withholds a drag's content until the drop: `getData` and a file item's
 * `getAsFile` answer only on `drop`, while `types` and each item's kind and type are readable all along. A zone that
 * reads content early gets nothing here, as it would in a browser, so these events catch it.
 */
import { vi, type Mock } from 'vitest';

import { PRIOR_CHAT_DRAG_MIME } from '@/lib/chat/priorChatDrag';

export type DragEventName = 'dragenter' | 'dragover' | 'dragleave' | 'drop';

interface DragItemInit {
  kind: 'file' | 'string';
  type: string;
  file?: File;
}

export interface DragPayload {
  types: string[];
  items: DragItemInit[];
  /** What `getData` returns by type, on drop only. */
  data: Record<string, string>;
  effectAllowed: DataTransfer['effectAllowed'];
}

export type DragEventDouble = React.DragEvent & {
  preventDefault: Mock;
  stopPropagation: Mock;
  dataTransfer: { dropEffect: DataTransfer['dropEffect'] };
};

export interface DragEventOptions {
  target?: EventTarget | null;
  clientX?: number;
  clientY?: number;
}

export function protectedDragEvent(
  name: DragEventName,
  payload: DragPayload,
  { target = null, clientX = 100, clientY = 100 }: DragEventOptions = {},
): DragEventDouble {
  const readable = name === 'drop';
  const event = {
    type: name,
    target,
    clientX,
    clientY,
    defaultPrevented: false,
    dataTransfer: {
      types: payload.types,
      effectAllowed: payload.effectAllowed,
      dropEffect: 'none' as DataTransfer['dropEffect'],
      items: payload.items.map((item) => ({
        kind: item.kind,
        type: item.type,
        getAsFile: () => (readable ? (item.file ?? null) : null),
      })),
      getData: (type: string) => (readable ? (payload.data[type] ?? '') : ''),
    },
    preventDefault: vi.fn(() => {
      event.defaultPrevented = true;
    }),
    stopPropagation: vi.fn(),
  };
  return event as unknown as DragEventDouble;
}

export const filesDrag = (...files: File[]): DragPayload => ({
  types: ['Files'],
  items: files.map((file) => ({ kind: 'file', type: file.type, file })),
  data: {},
  effectAllowed: 'all',
});

/**
 * A link, an image, or an image inside a link, dragged from a web page: Chromium offers the address as `text/uri-list`
 * and no file item, whichever of the three it is.
 */
export const linkDrag = (...addresses: string[]): DragPayload => ({
  types: ['text/uri-list', 'text/plain', 'text/html'],
  items: [
    { kind: 'string', type: 'text/uri-list' },
    { kind: 'string', type: 'text/plain' },
    { kind: 'string', type: 'text/html' },
  ],
  data: { 'text/uri-list': addresses.join('\r\n'), 'text/plain': addresses.join('\n') },
  effectAllowed: 'copyLink',
});

/** A browser that hands over the picture itself along with its address. */
export const imageFileDrag = (address: string, file: File): DragPayload => ({
  types: ['Files', 'text/uri-list'],
  items: [
    { kind: 'file', type: file.type, file },
    { kind: 'string', type: 'text/uri-list' },
  ],
  data: { 'text/uri-list': address },
  effectAllowed: 'copyLink',
});

/** A browser that hands over a shortcut file along with the link's address. */
export const stubFileLinkDrag = (address: string, stub: File): DragPayload => ({
  types: ['Files', 'text/uri-list'],
  items: [
    { kind: 'file', type: stub.type, file: stub },
    { kind: 'string', type: 'text/uri-list' },
  ],
  data: { 'text/uri-list': address },
  effectAllowed: 'copyLink',
});

export const textDrag = (text: string): DragPayload => ({
  types: ['text/plain'],
  items: [{ kind: 'string', type: 'text/plain' }],
  data: { 'text/plain': text },
  effectAllowed: 'copyMove',
});

export const sessionDrag = (raw: string): DragPayload => ({
  types: [PRIOR_CHAT_DRAG_MIME],
  items: [{ kind: 'string', type: PRIOR_CHAT_DRAG_MIME }],
  data: { [PRIOR_CHAT_DRAG_MIME]: raw },
  effectAllowed: 'copy',
});
