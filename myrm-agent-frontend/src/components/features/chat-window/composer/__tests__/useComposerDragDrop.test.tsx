/**
 * The composer's drop zones together: files, a prior chat and links, each claiming only its own kind of drag, with
 * text left to the textarea. Every kind of payload goes through every event the browser sends, as events of the
 * protected-mode double.
 */
import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import {
  type DragEventDouble,
  type DragEventName,
  type DragEventOptions,
  type DragPayload,
  filesDrag,
  imageFileDrag,
  linkDrag,
  protectedDragEvent,
  sessionDrag,
  stubFileLinkDrag,
  textDrag,
} from '@/hooks/ui/__tests__/protectedDragEvent';
import useChatStore from '@/store/useChatStore';

const { focusMessageInput, folder, stableT, toastInfo } = vi.hoisted(() => ({
  focusMessageInput: vi.fn(),
  folder: { dragging: false },
  stableT: (key: string) => key,
  toastInfo: vi.fn(),
}));

vi.mock('sonner', () => ({ toast: { error: vi.fn(), info: toastInfo } }));
vi.mock('next-intl', () => ({ useTranslations: () => stableT }));
vi.mock('@/lib/chat/focusMessageInput', () => ({ focusMessageInput }));
vi.mock('@/hooks/message-input/useDesktopFolderDrop', () => ({
  useDesktopFolderDrop: () => ({ isDraggingOver: folder.dragging }),
}));

import { useComposerDragDrop } from '../useComposerDragDrop';

const PNG = new File(['x'], 'a.png', { type: 'image/png' });
const PDF = new File(['x'], 'a.pdf', { type: 'application/pdf' });
const STUB = new File([''], 'page.url', { type: '' });
const NOTE = new File(['x'], 'page.txt', { type: 'text/plain' });
const SESSION = JSON.stringify({ chatId: 'chat-2', title: 'Beta plan' });
const LINK = linkDrag('https://example.com/docs/a');

const HANDLER = { dragenter: 'onDragEnter', dragover: 'onDragOver', dragleave: 'onDragLeave', drop: 'onDrop' } as const;
const EVENTS = ['dragenter', 'dragover', 'dragleave', 'drop'] as const;

const form = () => document.createElement('form');
const textarea = () => document.createElement('textarea');
const references = () => useChatStore.getState().mentionReferences;

function mountComposer(disabled = false) {
  const onFilesSelected = vi.fn();
  const view = renderHook((props: { disabled: boolean }) => useComposerDragDrop({ ...props, onFilesSelected }), {
    initialProps: { disabled },
  });
  const fire = (name: DragEventName, payload: DragPayload, options?: DragEventOptions): DragEventDouble => {
    const event = protectedDragEvent(name, payload, { target: form(), ...options });
    act(() => view.result.current.dragHandlers[HANDLER[name]](event));
    return event;
  };
  return { ...view, fire, onFilesSelected, composer: view.result };
}

beforeEach(() => {
  focusMessageInput.mockReset();
  toastInfo.mockReset();
  folder.dragging = false;
  useChatStore.setState({ chatId: 'composer-1', mentionReferences: [] });
});

describe('a drag of local files', () => {
  it('shows the files overlay, asks for a copy and ends with the leave', () => {
    const { composer, fire } = mountComposer();

    const enter = fire('dragenter', filesDrag(PNG));
    expect(composer.current.dragKind).toBe('files');
    expect(enter.defaultPrevented).toBe(true);
    expect(enter.stopPropagation).toHaveBeenCalled();
    expect(fire('dragover', filesDrag(PNG)).dataTransfer.dropEffect).toBe('copy');

    fire('dragleave', filesDrag(PNG));
    expect(composer.current.dragKind).toBeNull();
  });

  it('attaches the dropped files and cites nothing', () => {
    const { composer, fire, onFilesSelected } = mountComposer();

    fire('dragenter', filesDrag(PNG, PDF));
    const drop = fire('drop', filesDrag(PNG, PDF));

    expect(onFilesSelected).toHaveBeenCalledWith([PNG, PDF]);
    expect(drop.defaultPrevented).toBe(true);
    expect(composer.current.dragKind).toBeNull();
    expect(references()).toEqual([]);
  });

  it('attaches the picture of an image whose address came along, not the address', () => {
    const { composer, fire, onFilesSelected } = mountComposer();

    fire('dragenter', imageFileDrag('https://example.com/a.png', PNG));
    expect(composer.current.dragKind).toBe('files');
    fire('drop', imageFileDrag('https://example.com/a.png', PNG));

    expect(onFilesSelected).toHaveBeenCalledWith([PNG]);
    expect(references()).toEqual([]);
  });

  it('shows the files overlay for a folder dragged in from the desktop too', () => {
    folder.dragging = true;
    const { composer } = mountComposer();

    expect(composer.current.dragKind).toBe('files');
  });
});

describe('a drag of a link', () => {
  it('shows the link overlay, asks for a link effect and ends with the leave', () => {
    const { composer, fire } = mountComposer();

    const enter = fire('dragenter', LINK);
    expect(composer.current.dragKind).toBe('link');
    expect(enter.defaultPrevented).toBe(true);
    expect(enter.stopPropagation).toHaveBeenCalled();

    // The files zone, which does not take a link, cancels the event first: the effect the link zone asks for stands.
    expect(fire('dragover', LINK).dataTransfer.dropEffect).toBe('link');

    fire('dragleave', LINK);
    expect(composer.current.dragKind).toBeNull();
  });

  it('cites the link as a url reference of its host and path, takes the cursor and cancels the drop so no address lands in the text', () => {
    const { composer, fire, onFilesSelected } = mountComposer();

    fire('dragenter', LINK);
    const drop = fire('drop', LINK, { target: textarea() });

    expect(references()).toEqual([
      {
        type: 'url',
        label: 'example.com/docs/a',
        url: 'https://example.com/docs/a',
        source: 'special',
        size: null,
      },
    ]);
    expect(drop.defaultPrevented).toBe(true);
    expect(focusMessageInput).toHaveBeenCalledTimes(1);
    expect(onFilesSelected).not.toHaveBeenCalled();
    expect(composer.current.dragKind).toBeNull();
  });

  it('cites each link of a drop once, and a link dropped again is not cited again', () => {
    const { fire } = mountComposer();

    fire('drop', linkDrag('https://a.com/1', 'https://a.com/2.', 'https://a.com/1'));
    fire('drop', linkDrag('https://a.com/2'));

    expect(references().map((reference) => reference.url)).toEqual(['https://a.com/1', 'https://a.com/2']);
  });

  it('takes a link while the agent runs or in fast mode, when files and sessions are turned off', () => {
    const { composer, fire, onFilesSelected } = mountComposer(true);

    fire('dragenter', LINK);
    expect(composer.current.dragKind).toBe('link');
    fire('drop', LINK);
    expect(references()).toHaveLength(1);

    const files = fire('drop', filesDrag(PNG));
    expect(onFilesSelected).not.toHaveBeenCalled();
    expect(files.defaultPrevented).toBe(true);
    expect(files.dataTransfer.dropEffect).toBe('none');
  });

  it('cites the link and discards the shortcut file that came with it', () => {
    const { composer, fire, onFilesSelected } = mountComposer();

    fire('dragenter', stubFileLinkDrag('https://example.com/x', STUB));
    expect(composer.current.dragKind).toBe('link');
    fire('drop', stubFileLinkDrag('https://example.com/x', STUB));

    expect(references().map((reference) => reference.url)).toEqual(['https://example.com/x']);
    expect(onFilesSelected).not.toHaveBeenCalled();

    // Both zones took the drag and both ended with the drop: the next drag starts from zero.
    fire('dragenter', filesDrag(PNG));
    fire('dragleave', filesDrag(PNG));
    expect(composer.current.dragKind).toBeNull();
  });

  it('falls back to the file that came with an address the composer cannot cite', () => {
    const { fire, onFilesSelected } = mountComposer();

    fire('drop', stubFileLinkDrag('file:///Users/a/b.txt', NOTE));

    expect(onFilesSelected).toHaveBeenCalledWith([NOTE]);
    expect(references()).toEqual([]);
  });

  it.each([
    ['file://', 'file:///Users/a/b.txt'],
    ['data:', 'data:text/plain,hello'],
  ])('cancels a drop whose only address is %s and cites nothing', (_name, address) => {
    const { composer, fire } = mountComposer();

    fire('dragenter', linkDrag(address));
    const drop = fire('drop', linkDrag(address));

    expect(drop.defaultPrevented).toBe(true);
    expect(references()).toEqual([]);
    expect(focusMessageInput).not.toHaveBeenCalled();
    expect(composer.current.dragKind).toBeNull();
  });
});

describe('a drag of a prior chat', () => {
  it('shows the chat overlay and cites the chat on drop', () => {
    const { composer, fire } = mountComposer();

    fire('dragenter', sessionDrag(SESSION));
    expect(composer.current.dragKind).toBe('session');
    fire('drop', sessionDrag(SESSION));

    expect(references()).toMatchObject([{ type: 'prior_chat', path: 'chat-2' }]);
    expect(focusMessageInput).toHaveBeenCalledTimes(1);
    expect(composer.current.dragKind).toBeNull();
  });

  it('is turned off while the agent runs, like the files', () => {
    const { composer, fire } = mountComposer(true);

    fire('dragenter', sessionDrag(SESSION));
    fire('drop', sessionDrag(SESSION));

    expect(composer.current.dragKind).toBeNull();
    expect(references()).toEqual([]);
  });
});

describe('a drag of text', () => {
  it.each(EVENTS)('lets a %s over the textarea through: no cancel, no stop, no overlay', (name) => {
    const { composer, fire } = mountComposer();

    const event = fire(name, textDrag('hello'), { target: textarea() });

    expect(event.defaultPrevented).toBe(false);
    expect(event.stopPropagation).not.toHaveBeenCalled();
    expect(composer.current.dragKind).toBeNull();
  });

  it.each(['dragenter', 'dragover', 'drop'] as const)(
    'cancels a %s over the rest of the composer, where the browser would take the text elsewhere',
    (name) => {
      const { composer, fire } = mountComposer();

      const event = fire(name, textDrag('hello'));

      expect(event.defaultPrevented).toBe(true);
      expect(event.dataTransfer.dropEffect).toBe('none');
      expect(event.stopPropagation).not.toHaveBeenCalled();
      expect(composer.current.dragKind).toBeNull();
    },
  );

  it('does not disturb the count of the drags the composer does take', () => {
    const { composer, fire } = mountComposer();

    for (let pass = 0; pass < 3; pass += 1) {
      fire('dragenter', textDrag('hello'), { target: textarea() });
      fire('dragleave', textDrag('hello'), { target: textarea() });
    }
    fire('dragenter', filesDrag(PNG));
    expect(composer.current.dragKind).toBe('files');

    fire('dragleave', filesDrag(PNG));
    expect(composer.current.dragKind).toBeNull();

    fire('dragenter', LINK);
    expect(composer.current.dragKind).toBe('link');
    fire('dragleave', LINK);
    expect(composer.current.dragKind).toBeNull();
  });

  it('does not take one address typed as text for a link', () => {
    const { composer, fire } = mountComposer();

    fire('dragenter', textDrag('https://example.com/a'));
    fire('drop', textDrag('https://example.com/a'));

    expect(composer.current.dragKind).toBeNull();
    expect(references()).toEqual([]);
  });
});

describe('every kind of drag through every event', () => {
  it.each<[string, DragPayload, 'files' | 'link' | 'session' | null]>([
    ['files', filesDrag(PNG), 'files'],
    ['a link', LINK, 'link'],
    ['a link with a shortcut file', stubFileLinkDrag('https://example.com/x', STUB), 'link'],
    ['a prior chat', sessionDrag(SESSION), 'session'],
    ['text', textDrag('hello'), null],
  ])('%s ends clean: the overlay is on only between the first enter and the last leave', (_name, payload, kind) => {
    const { composer, fire } = mountComposer();

    fire('dragenter', payload);
    fire('dragenter', payload);
    expect(composer.current.dragKind).toBe(kind);
    fire('dragover', payload);
    fire('dragleave', payload);
    expect(composer.current.dragKind).toBe(kind);
    fire('dragleave', payload);
    expect(composer.current.dragKind).toBeNull();

    fire('dragenter', payload);
    fire('drop', payload);
    expect(composer.current.dragKind).toBeNull();
  });
});
