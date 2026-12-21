/**
 * Which zone a drag belongs to and what a drop carries: the classification every composer drop zone is built on.
 * Events come from the protected-mode double, so content is unreadable before the drop, as in a browser.
 */
import { describe, expect, it } from 'vitest';

import {
  type DragEventName,
  type DragPayload,
  filesDrag,
  imageFileDrag,
  linkDrag,
  protectedDragEvent,
  sessionDrag,
  stubFileLinkDrag,
  textDrag,
} from '@/hooks/ui/__tests__/protectedDragEvent';

import { type DragKind, claimsDrag, isDropOf, linkDropEffect, readDrop } from '../dragPayload';

const PNG = new File(['x'], 'a.png', { type: 'image/png' });
const PDF = new File(['x'], 'a.pdf', { type: 'application/pdf' });
const STUB = new File([''], 'page.url', { type: '' });
const SESSION = JSON.stringify({ chatId: 'chat-2', title: 'Beta' });
const NOTHING: DragPayload = { types: [], items: [], data: {}, effectAllowed: 'none' };
const KINDS: readonly DragKind[] = ['files', 'session', 'link'];

const transferOf = (payload: DragPayload, event: DragEventName = 'drop') =>
  protectedDragEvent(event, payload).dataTransfer;

describe('claimsDrag', () => {
  it.each<[string, DragPayload, DragKind[]]>([
    ['local files', filesDrag(PNG, PDF), ['files']],
    ['a link, an image or an image in a link of a web page', linkDrag('https://a.com/x'), ['link']],
    ['an image with its picture handed over too', imageFileDrag('https://a.com/a.png', PNG), ['files']],
    ['a link with a shortcut file', stubFileLinkDrag('https://a.com/x', STUB), ['files', 'link']],
    ['a prior chat', sessionDrag(SESSION), ['session']],
    ['selected text', textDrag('hello'), []],
    ['one address as plain text', textDrag('https://a.com/x'), []],
    ['nothing', NOTHING, []],
  ])('%s belongs to %j', (_name, payload, expected) => {
    expect(KINDS.filter((kind) => claimsDrag(kind, transferOf(payload)))).toEqual(expected);
  });

  it('judges a drag by the same rule on the way in, over, out and at the drop', () => {
    const payloads = [
      filesDrag(PNG),
      linkDrag('https://a.com/x'),
      imageFileDrag('https://a.com/a.png', PNG),
      stubFileLinkDrag('https://a.com/x', STUB),
      sessionDrag(SESSION),
      textDrag('hello'),
    ];

    for (const payload of payloads) {
      for (const kind of KINDS) {
        const answers = (['dragenter', 'dragover', 'dragleave', 'drop'] as const).map((event) =>
          claimsDrag(kind, transferOf(payload, event)),
        );

        expect(new Set(answers).size).toBe(1);
      }
    }
  });
});

describe('readDrop', () => {
  it('reads a session drop as its raw payload', () => {
    expect(readDrop(transferOf(sessionDrag(SESSION)))).toEqual({ kind: 'session', raw: SESSION });
  });

  it('reads a link drop as canonical links, one per line, without comments, blanks or repeats', () => {
    const payload = linkDrag('# a comment', 'https://a.com/x.', '', 'https://B.com/y', 'https://a.com/x');

    expect(readDrop(transferOf(payload))).toEqual({ kind: 'link', links: ['https://a.com/x', 'https://b.com/y'] });
  });

  it('reads CRLF and LF line ends alike', () => {
    const payload = linkDrag('https://a.com/1');
    payload.data['text/uri-list'] = 'https://a.com/1\r\nhttps://a.com/2\nhttps://a.com/3';

    expect(readDrop(transferOf(payload))).toEqual({
      kind: 'link',
      links: ['https://a.com/1', 'https://a.com/2', 'https://a.com/3'],
    });
  });

  it('reads at most ten links of one drop', () => {
    const addresses = Array.from({ length: 12 }, (_, index) => `https://a.com/${index}`);

    expect(readDrop(transferOf(linkDrag(...addresses)))).toEqual({ kind: 'link', links: addresses.slice(0, 10) });
  });

  it('reads a file drop as its files in order, skipping items that are not files', () => {
    const payload = filesDrag(PNG, PDF);
    payload.items.splice(1, 0, { kind: 'string', type: 'text/plain' });

    expect(readDrop(transferOf(payload))).toEqual({ kind: 'files', files: [PNG, PDF] });
  });

  it('prefers a link over the shortcut file that came with it', () => {
    expect(readDrop(transferOf(stubFileLinkDrag('https://a.com/x', STUB)))).toEqual({
      kind: 'link',
      links: ['https://a.com/x'],
    });
  });

  it('prefers the picture over its address when the browser hands over both', () => {
    expect(readDrop(transferOf(imageFileDrag('https://a.com/a.png', PNG)))).toEqual({ kind: 'files', files: [PNG] });
  });

  it.each([
    ['file://', 'file:///Users/a/b.txt'],
    ['data:', 'data:text/plain,hello'],
    ['an address without a scheme', 'a.com/x'],
  ])('falls back to the shortcut file when the only address is %s', (_name, address) => {
    expect(readDrop(transferOf(stubFileLinkDrag(address, STUB)))).toEqual({ kind: 'files', files: [STUB] });
  });

  it.each([
    ['file://', 'file:///Users/a/b.txt'],
    ['data:', 'data:text/plain,hello'],
  ])('reads nothing from a drop whose only address is %s and which has no file', (_name, address) => {
    expect(readDrop(transferOf(linkDrag(address)))).toBeNull();
  });

  it.each([
    ['one address as plain text', textDrag('https://a.com/x')],
    ['selected text', textDrag('hello')],
    ['nothing', NOTHING],
  ])('reads nothing from %s', (_name, payload) => {
    expect(readDrop(transferOf(payload))).toBeNull();
  });

  it('reads nothing before the drop: a browser withholds the content until then', () => {
    expect(readDrop(transferOf(linkDrag('https://a.com/x'), 'dragover'))).toBeNull();
    expect(readDrop(transferOf(filesDrag(PNG), 'dragenter'))).toBeNull();
  });
});

describe('isDropOf', () => {
  it('narrows a drop to its own kind and to nothing else', () => {
    const content = readDrop(transferOf(linkDrag('https://a.com/x')));

    expect(isDropOf(content, 'link')).toBe(true);
    expect(isDropOf(content, 'files')).toBe(false);
    expect(isDropOf(null, 'link')).toBe(false);
  });
});

describe('linkDropEffect', () => {
  it.each<[DataTransfer['effectAllowed'], 'link' | 'copy']>([
    ['link', 'link'],
    ['copyLink', 'link'],
    ['linkMove', 'link'],
    ['all', 'link'],
    ['uninitialized', 'link'],
    ['copy', 'copy'],
    ['move', 'copy'],
    ['copyMove', 'copy'],
    ['none', 'copy'],
  ])('answers %s with %s', (effectAllowed, expected) => {
    expect(linkDropEffect(transferOf({ ...linkDrag('https://a.com/x'), effectAllowed }))).toBe(expected);
  });
});
