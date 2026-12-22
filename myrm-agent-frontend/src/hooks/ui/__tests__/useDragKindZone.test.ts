/**
 * The drop zone primitive: a zone claims, counts, cancels and reports only the drags of its own kind, and what it does
 * not claim it leaves to the page, so text still drops into a field while a link or file nobody took never opens a tab.
 */
import { act, renderHook } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { DragKind } from '@/lib/chat/dragPayload';

import { useDragKindZone } from '../useDragKindZone';
import {
  type DragEventDouble,
  type DragEventName,
  type DragEventOptions,
  type DragPayload,
  filesDrag,
  imageFileDrag,
  linkDrag,
  protectedDragEvent,
  stubFileLinkDrag,
  textDrag,
} from './protectedDragEvent';

const PNG = new File(['x'], 'a.png', { type: 'image/png' });
const STUB = new File([''], 'page.url', { type: '' });
const LINK = linkDrag('https://a.com/x');

const HANDLER = { dragenter: 'onDragEnter', dragover: 'onDragOver', dragleave: 'onDragLeave', drop: 'onDrop' } as const;

function mountZone(kind: DragKind, disabled = false) {
  const onDrop = vi.fn();
  const view = renderHook(
    (props: { disabled: boolean }) => useDragKindZone({ kind, disabled: props.disabled, onDrop }),
    {
      initialProps: { disabled },
    },
  );
  const fire = (name: DragEventName, payload: DragPayload, options?: DragEventOptions): DragEventDouble => {
    const event = protectedDragEvent(name, payload, options);
    act(() => view.result.current.dragHandlers[HANDLER[name]](event));
    return event;
  };
  return { ...view, onDrop, fire, zone: view.result };
}

const field = (tag: 'textarea' | 'input', type?: string): HTMLElement => {
  const element = document.createElement(tag);
  if (type) {
    element.setAttribute('type', type);
  }
  return element;
};

const editableDiv = (value: 'true' | 'false' | 'plaintext-only'): HTMLElement => {
  const element = document.createElement('div');
  element.setAttribute('contenteditable', value);
  return element;
};

const NOT_EDITABLE = (): HTMLElement => document.createElement('div');

describe('a zone and the drags of its kind', () => {
  it('takes a drag in: cancels it, keeps it from other handlers and shows the zone as active', () => {
    const { zone, fire } = mountZone('files');

    const event = fire('dragenter', filesDrag(PNG));

    expect(event.defaultPrevented).toBe(true);
    expect(event.stopPropagation).toHaveBeenCalled();
    expect(zone.current.isDragging).toBe(true);
  });

  it('asks the browser for a copy while a drag of files is over it', () => {
    const { fire } = mountZone('files');

    const event = fire('dragover', filesDrag(PNG));

    expect(event.defaultPrevented).toBe(true);
    expect(event.stopPropagation).toHaveBeenCalled();
    expect(event.dataTransfer.dropEffect).toBe('copy');
  });

  it.each<[string, DragPayload, DataTransfer['dropEffect']]>([
    ['a source that offers links', linkDrag('https://a.com/x'), 'link'],
    ['a source that offers only a copy', { ...linkDrag('https://a.com/x'), effectAllowed: 'copy' }, 'copy'],
  ])('asks for the effect of %s while a link is over it', (_name, payload, expected) => {
    const { fire } = mountZone('link');

    expect(fire('dragover', payload).dataTransfer.dropEffect).toBe(expected);
  });

  it('stays active across the enters and leaves of the elements inside it, and ends with the last leave', () => {
    const { zone, fire } = mountZone('files');

    fire('dragenter', filesDrag(PNG));
    fire('dragenter', filesDrag(PNG));
    fire('dragleave', filesDrag(PNG));
    expect(zone.current.isDragging).toBe(true);

    fire('dragleave', filesDrag(PNG));
    expect(zone.current.isDragging).toBe(false);
  });

  it('never counts below zero: a leave nobody entered for does not owe the next drag a leave', () => {
    const { zone, fire } = mountZone('files');

    fire('dragleave', filesDrag(PNG));
    fire('dragleave', filesDrag(PNG));
    fire('dragenter', filesDrag(PNG));
    expect(zone.current.isDragging).toBe(true);

    fire('dragleave', filesDrag(PNG));
    expect(zone.current.isDragging).toBe(false);
  });

  it.each<[string, DragEventOptions]>([
    ['left', { clientX: 0, clientY: 100 }],
    ['top', { clientX: 100, clientY: 0 }],
    ['right', { clientX: window.innerWidth, clientY: 100 }],
    ['bottom', { clientX: 100, clientY: window.innerHeight }],
  ])('ends with a leave at the %s edge of the window however many enters it saw', (_name, options) => {
    const { zone, fire } = mountZone('files');

    fire('dragenter', filesDrag(PNG));
    fire('dragenter', filesDrag(PNG));
    fire('dragenter', filesDrag(PNG));
    fire('dragleave', filesDrag(PNG), options);
    expect(zone.current.isDragging).toBe(false);

    fire('dragenter', filesDrag(PNG));
    fire('dragleave', filesDrag(PNG));
    expect(zone.current.isDragging).toBe(false);
  });

  it('ends with a drop, whatever the drop carries, and starts the next drag from zero', () => {
    const { zone, fire } = mountZone('files');

    fire('dragenter', filesDrag(PNG));
    fire('dragenter', filesDrag(PNG));
    fire('drop', filesDrag(PNG));
    expect(zone.current.isDragging).toBe(false);

    fire('dragenter', filesDrag(PNG));
    fire('dragleave', filesDrag(PNG));
    expect(zone.current.isDragging).toBe(false);
  });

  it('hands a drop that carries its kind to the callback once', () => {
    const { fire, onDrop } = mountZone('files');

    const event = fire('drop', filesDrag(PNG));

    expect(onDrop).toHaveBeenCalledTimes(1);
    expect(onDrop).toHaveBeenCalledWith({ kind: 'files', files: [PNG] });
    expect(event.defaultPrevented).toBe(true);
    expect(event.stopPropagation).toHaveBeenCalled();
  });

  it('takes a drop but does nothing with it when the drop turns out to be of another kind', () => {
    const { fire, onDrop } = mountZone('files');

    const event = fire('drop', stubFileLinkDrag('https://a.com/x', STUB));

    expect(onDrop).not.toHaveBeenCalled();
    expect(event.defaultPrevented).toBe(true);
  });

  it('takes a drop with nothing legal in it and does nothing with it', () => {
    const { fire, onDrop } = mountZone('link');

    const event = fire('drop', linkDrag('file:///Users/a/b.txt'));

    expect(onDrop).not.toHaveBeenCalled();
    expect(event.defaultPrevented).toBe(true);
  });

  it('leaves an image whose picture came along to the files zone: the link zone does not take it', () => {
    const link = mountZone('link');
    const files = mountZone('files');

    link.fire('drop', imageFileDrag('https://a.com/a.png', PNG));
    files.fire('drop', imageFileDrag('https://a.com/a.png', PNG));

    expect(link.onDrop).not.toHaveBeenCalled();
    expect(files.onDrop).toHaveBeenCalledWith({ kind: 'files', files: [PNG] });
  });

  it('keeps one handler object while its inputs are unchanged', () => {
    const { zone, rerender } = mountZone('files');
    const first = zone.current.dragHandlers;

    rerender({ disabled: false });

    expect(zone.current.dragHandlers).toBe(first);
  });
});

describe('a zone and the drags it does not claim', () => {
  it.each<[string, DragKind, DragPayload, DragPayload]>([
    ['text over a files zone', 'files', textDrag('hello'), filesDrag(PNG)],
    ['a link over a files zone', 'files', LINK, filesDrag(PNG)],
    ['files over a link zone', 'link', filesDrag(PNG), LINK],
    ['text over a link zone', 'link', textDrag('hello'), LINK],
    ['an image with its picture over a link zone', 'link', imageFileDrag('https://a.com/a.png', PNG), LINK],
  ])('counts %s for nothing: no count, no overlay, no stop', (_name, kind, stranger, own) => {
    const { zone, fire } = mountZone(kind);

    const enter = fire('dragenter', stranger);
    expect(zone.current.isDragging).toBe(false);
    expect(enter.stopPropagation).not.toHaveBeenCalled();

    // Leaves of the stranger must not eat into the count of the drag the zone does take.
    fire('dragleave', stranger);
    fire('dragleave', stranger);
    fire('dragenter', own);
    expect(zone.current.isDragging).toBe(true);

    fire('dragleave', own);
    expect(zone.current.isDragging).toBe(false);
  });

  it.each<DragEventName>(['dragenter', 'dragover', 'drop'])(
    'cancels a %s of a drag nobody takes where the browser would open it, and marks it not droppable',
    (name) => {
      const { fire, onDrop } = mountZone('files');

      const event = fire(name, LINK, { target: NOT_EDITABLE() });

      expect(event.defaultPrevented).toBe(true);
      expect(event.dataTransfer.dropEffect).toBe('none');
      expect(event.stopPropagation).not.toHaveBeenCalled();
      expect(onDrop).not.toHaveBeenCalled();
    },
  );

  it('leaves a leave alone: it cannot be cancelled and nobody took the drag', () => {
    const { fire } = mountZone('files');

    const event = fire('dragleave', LINK, { target: NOT_EDITABLE() });

    expect(event.defaultPrevented).toBe(false);
    expect(event.stopPropagation).not.toHaveBeenCalled();
  });

  it.each<[string, () => HTMLElement]>([
    ['a textarea', () => field('textarea')],
    ['a text input', () => field('input', 'text')],
    ['an input without a type', () => field('input')],
    ['a search input', () => field('input', 'search')],
    ['an editable element', () => editableDiv('true')],
    ['a plain-text editable element', () => editableDiv('plaintext-only')],
  ])('lets text dropped into %s through untouched', (_name, make) => {
    const { zone, fire } = mountZone('files');

    for (const name of ['dragenter', 'dragover', 'drop'] as const) {
      const event = fire(name, textDrag('hello'), { target: make() });

      expect(event.defaultPrevented).toBe(false);
      expect(event.stopPropagation).not.toHaveBeenCalled();
    }
    expect(zone.current.isDragging).toBe(false);
  });

  it('lets an unclaimed link dropped into a text field through: the field inserts its address as text', () => {
    const { fire } = mountZone('files');

    expect(fire('drop', LINK, { target: field('textarea') }).defaultPrevented).toBe(false);
  });

  it('reads the editable state of the element under the pointer and of its ancestors', () => {
    const host = editableDiv('true');
    const inside = document.createElement('span');
    host.append(inside);
    const frozen = editableDiv('false');
    const frozenInside = document.createElement('span');
    frozen.append(frozenInside);
    const { fire } = mountZone('files');

    expect(fire('drop', textDrag('hello'), { target: inside }).defaultPrevented).toBe(false);
    expect(fire('drop', textDrag('hello'), { target: frozen }).defaultPrevented).toBe(true);
    expect(fire('drop', textDrag('hello'), { target: frozenInside }).defaultPrevented).toBe(true);
  });

  it.each<[string, () => EventTarget | null]>([
    ['a checkbox', () => field('input', 'checkbox')],
    ['a file input', () => field('input', 'file')],
    ['a button', () => document.createElement('button')],
    ['a plain element', NOT_EDITABLE],
    ['no element', () => null],
  ])('cancels text dropped onto %s, where nothing takes text', (_name, make) => {
    const { fire } = mountZone('files');

    const event = fire('drop', textDrag('hello'), { target: make() });

    expect(event.defaultPrevented).toBe(true);
    expect(event.dataTransfer.dropEffect).toBe('none');
  });

  it('cancels files dropped into a text field that no zone takes them for: a field takes text, not files', () => {
    const { fire } = mountZone('files', true);

    const event = fire('drop', filesDrag(PNG), { target: field('textarea') });

    expect(event.defaultPrevented).toBe(true);
    expect(event.dataTransfer.dropEffect).toBe('none');
  });

  it('leaves an event another zone already cancelled as that zone left it', () => {
    const { zone } = mountZone('files');
    const event = protectedDragEvent('dragover', LINK, { target: NOT_EDITABLE() });
    event.preventDefault();
    event.dataTransfer.dropEffect = 'link';
    event.preventDefault.mockClear();

    act(() => zone.current.dragHandlers.onDragOver(event));

    expect(event.preventDefault).not.toHaveBeenCalled();
    expect(event.dataTransfer.dropEffect).toBe('link');
  });
});

describe('a disabled zone', () => {
  it('takes nothing: a drag of its own kind is an unclaimed one to it', () => {
    const { zone, fire, onDrop } = mountZone('files', true);

    const enter = fire('dragenter', filesDrag(PNG), { target: NOT_EDITABLE() });
    const drop = fire('drop', filesDrag(PNG), { target: NOT_EDITABLE() });

    expect(zone.current.isDragging).toBe(false);
    expect(enter.stopPropagation).not.toHaveBeenCalled();
    expect(enter.defaultPrevented).toBe(true);
    expect(drop.defaultPrevented).toBe(true);
    expect(onDrop).not.toHaveBeenCalled();
  });

  it('is not left active by a drag that began before it was turned off', () => {
    const { zone, fire, rerender } = mountZone('files');

    fire('dragenter', filesDrag(PNG));
    expect(zone.current.isDragging).toBe(true);

    rerender({ disabled: true });
    expect(zone.current.isDragging).toBe(false);

    fire('dragleave', filesDrag(PNG));
    rerender({ disabled: false });
    expect(zone.current.isDragging).toBe(false);
  });
});
