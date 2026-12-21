/**
 * [INPUT]
 * - @/lib/chat/priorChatDrag (POS: the session drag's MIME and its presence test)
 * - @/lib/chat/linkReference::normalizeLinks (POS: what counts as a link)
 *
 * [OUTPUT]
 * - DragKind: The three payloads the composer takes: files, a prior chat, links.
 * - DropContent / DropOf: What a drop carries, once one kind has won.
 * - claimsDrag: Whether a drag carries a kind of payload, judged from what the browser shows before the drop.
 * - readDrop: Reads a drop's content and picks the kind that wins.
 * - isDropOf: Narrows a drop's content to one kind.
 * - linkDropEffect: The drop effect a link drag asks for.
 *
 * [POS]
 * Classifies drag payloads for the zones of `useDragKindZone`. A browser withholds the content of a drag until the drop
 * (protected mode) but shows `types` and each item's kind and type all along, so `claimsDrag` reads only those and
 * `readDrop` is the only place that reads content: both come from here so a kind's zone counts a drag on the way in
 * and on the way out by the same rule.
 */

import { normalizeLinks } from '@/lib/chat/linkReference';
import { PRIOR_CHAT_DRAG_MIME, hasPriorChatDragType } from '@/lib/chat/priorChatDrag';

export type DragKind = 'files' | 'session' | 'link';

export type DropContent =
  { kind: 'session'; raw: string } | { kind: 'link'; links: string[] } | { kind: 'files'; files: File[] };

export type DropOf<K extends DragKind> = Extract<DropContent, { kind: K }>;

const FILES_TYPE = 'Files';
const URI_LIST_TYPE = 'text/uri-list';

const isImageType = (type: string): boolean => type.startsWith('image/');

const hasType = (dataTransfer: DataTransfer, type: string): boolean => Array.from(dataTransfer.types).includes(type);

/**
 * A web page's image is dragged as its address with no file item, but some browsers also hand over the picture itself:
 * that one is an image to attach, not a link to cite.
 */
const carriesImageFile = (dataTransfer: DataTransfer): boolean =>
  Array.from(dataTransfer.items).some((item) => item.kind === 'file' && isImageType(item.type));

export function claimsDrag(kind: DragKind, dataTransfer: DataTransfer): boolean {
  switch (kind) {
    case 'session':
      return hasPriorChatDragType(dataTransfer);
    case 'files':
      return hasType(dataTransfer, FILES_TYPE);
    case 'link':
      return hasType(dataTransfer, URI_LIST_TYPE) && !carriesImageFile(dataTransfer);
  }
}

function droppedFiles(dataTransfer: DataTransfer): File[] {
  const files: File[] = [];
  for (const item of Array.from(dataTransfer.items)) {
    const file = item.kind === 'file' ? item.getAsFile() : null;
    if (file) {
      files.push(file);
    }
  }
  return files;
}

/** A `text/uri-list` holds one address per line; its comment (`#`) and blank lines are no address and fall out. */
const droppedLinks = (dataTransfer: DataTransfer): string[] =>
  normalizeLinks(dataTransfer.getData(URI_LIST_TYPE).split(/\r?\n/));

/**
 * A drag can carry more than one payload (a link dragged from a desktop browser comes with a stub file), and a drop
 * does one thing: the session if it is one, else the links if there is a legal one and no picture to attach, else the
 * files; `null` when it carries nothing the composer takes (for instance only a `file://` or `data:` address).
 */
export function readDrop(dataTransfer: DataTransfer): DropContent | null {
  if (hasPriorChatDragType(dataTransfer)) {
    return { kind: 'session', raw: dataTransfer.getData(PRIOR_CHAT_DRAG_MIME) };
  }
  const files = droppedFiles(dataTransfer);
  const links = hasType(dataTransfer, URI_LIST_TYPE) ? droppedLinks(dataTransfer) : [];
  if (links.length > 0 && !files.some((file) => isImageType(file.type))) {
    return { kind: 'link', links };
  }
  return files.length > 0 ? { kind: 'files', files } : null;
}

export const isDropOf = <K extends DragKind>(content: DropContent | null, kind: K): content is DropOf<K> =>
  content?.kind === kind;

/** A browser only honors a drop effect its source allows: `link` when the source offers it, else `copy`. */
export function linkDropEffect(dataTransfer: DataTransfer): 'link' | 'copy' {
  const allowed = dataTransfer.effectAllowed;
  return allowed === 'all' || allowed === 'uninitialized' || /link/i.test(allowed) ? 'link' : 'copy';
}
