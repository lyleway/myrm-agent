/**
 * What counts as a link the user hands the composer, and what that link becomes: the canonical address, a bounded
 * list, a one-line label and the `url` reference.
 */
import { describe, expect, it } from 'vitest';

import { linkLabel, normalizeLinks, urlMentionReference } from '../linkReference';

const ORIGIN = 'https://a.com/';
const longLink = (length: number) => `${ORIGIN}${'p'.repeat(length - ORIGIN.length)}`;

describe('normalizeLinks', () => {
  it.each<[string, string, string]>([
    ['lowercases scheme and host', 'HTTPS://Example.COM/Path', 'https://example.com/Path'],
    ['gives a bare origin its slash', 'http://localhost:3000', 'http://localhost:3000/'],
    ['escapes what an address cannot hold', 'https://a.com/a b', 'https://a.com/a%20b'],
    [
      'escapes a non-ASCII path',
      'https://zh.wikipedia.org/wiki/中文',
      'https://zh.wikipedia.org/wiki/%E4%B8%AD%E6%96%87',
    ],
    ['keeps query and fragment', 'https://a.com/x?q=1&r=2#top', 'https://a.com/x?q=1&r=2#top'],
    ['trims surrounding whitespace', '  https://a.com/x \t', 'https://a.com/x'],
    ['drops a full stop after the link', 'https://a.com/x.', 'https://a.com/x'],
    [
      'drops a comma, colon, semicolon, exclamation or question mark after the link',
      'https://a.com/x,;:!?',
      'https://a.com/x',
    ],
    ['drops a quote after the link', `https://a.com/x'"`, 'https://a.com/x'],
    ['drops CJK sentence punctuation after the link', 'https://a.com/x。，、；：！？', 'https://a.com/x'],
    ['drops a bracket nothing opened', 'https://a.com/x).', 'https://a.com/x'],
    [
      'keeps a bracket the address opened',
      'https://en.wikipedia.org/wiki/Function_(mathematics)',
      'https://en.wikipedia.org/wiki/Function_(mathematics)',
    ],
    [
      'keeps a balanced bracket and drops the full stop after it',
      'https://en.wikipedia.org/wiki/Function_(mathematics).',
      'https://en.wikipedia.org/wiki/Function_(mathematics)',
    ],
    ['drops an unbalanced square or curly bracket', 'https://a.com/x]}', 'https://a.com/x'],
  ])('%s', (_name, candidate, expected) => {
    expect(normalizeLinks([candidate])).toEqual([expected]);
  });

  it.each([
    ['a file address', 'file:///etc/passwd'],
    ['a data address', 'data:text/html,<b>hi</b>'],
    ['a script address', 'javascript:alert(1)'],
    ['an ftp address', 'ftp://a.com/x'],
    ['a mail address', 'mailto:a@b.com'],
    ['a host without a scheme', 'example.com/x'],
    ['a scheme without a host', 'http://'],
    ['a host with a space', 'http://exa mple.com'],
    ['an empty text', ''],
    ['blank text', '   '],
    ['only punctuation', '.,;'],
  ])('refuses %s', (_name, candidate) => {
    expect(normalizeLinks([candidate])).toEqual([]);
  });

  it('keeps a link of exactly the length cap and refuses one character more', () => {
    expect(normalizeLinks([longLink(4096)])).toEqual([longLink(4096)]);
    expect(normalizeLinks([longLink(4097)])).toEqual([]);
  });

  it('counts the length of the escaped address, which is what the request carries', () => {
    expect(normalizeLinks([`${ORIGIN}${'中'.repeat(500)}`])).toEqual([]);
    expect(normalizeLinks([`${ORIGIN}${'中'.repeat(400)}`])).toHaveLength(1);
  });

  it('lists each address once, in the order first seen, by its canonical form', () => {
    expect(normalizeLinks(['https://a.com/x', 'https://b.com/', 'HTTPS://A.COM/x', 'https://a.com/x.'])).toEqual([
      'https://a.com/x',
      'https://b.com/',
    ]);
  });

  it('skips what is no link without losing the links around it', () => {
    expect(normalizeLinks(['file:///x', 'https://a.com/1', 'nonsense', 'https://a.com/2'])).toEqual([
      'https://a.com/1',
      'https://a.com/2',
    ]);
  });

  it('stops at ten distinct links, the number the server reads from one message', () => {
    const candidates = Array.from({ length: 12 }, (_, index) => `https://a.com/${index}`);

    expect(normalizeLinks(candidates)).toEqual(candidates.slice(0, 10));
  });

  it('counts repeats toward nothing: the tenth distinct link is still found behind them', () => {
    const repeats = Array.from({ length: 30 }, () => 'https://a.com/same');
    const distinct = Array.from({ length: 9 }, (_, index) => `https://a.com/${index}`);

    expect(normalizeLinks([...repeats, ...distinct])).toHaveLength(10);
  });

  it('reads any iterable of candidates', () => {
    expect(normalizeLinks(new Set(['https://a.com/x']))).toEqual(['https://a.com/x']);
  });
});

describe('linkLabel', () => {
  it.each<[string, string, string]>([
    ['shows host and path', 'https://example.com/docs/a', 'example.com/docs/a'],
    ['leaves out query and fragment', 'https://example.com/docs/a?x=1#top', 'example.com/docs/a'],
    ['shows a bare host alone', 'https://example.com/', 'example.com'],
    ['keeps the port', 'http://localhost:3000/app', 'localhost:3000/app'],
    ['leaves credentials out', 'https://user:secret@example.com/a', 'example.com/a'],
    [
      'reads an escaped path as people write it',
      'https://zh.wikipedia.org/wiki/%E4%B8%AD%E6%96%87',
      'zh.wikipedia.org/wiki/中文',
    ],
    ['keeps an escaped separator escaped', 'https://a.com/a%2Fb', 'a.com/a%2Fb'],
    ['keeps an escaped control character escaped', 'https://a.com/a%0Ab', 'a.com/a%0Ab'],
    ['keeps a malformed escape as written', 'https://a.com/%E4%B8', 'a.com/%E4%B8'],
  ])('%s', (_name, link, expected) => {
    expect(linkLabel(link)).toBe(expected);
  });

  it('keeps a label of eighty characters whole and cuts a longer one to eighty, ellipsis included', () => {
    const host = 'a.com';
    const whole = `${host}/${'p'.repeat(80 - host.length - 1)}`;

    expect(linkLabel(`https://${whole}`)).toBe(whole);

    const cut = linkLabel(`https://${whole}p`);
    expect(Array.from(cut)).toHaveLength(80);
    expect(cut).toBe(`${whole.slice(0, 79)}…`);
  });

  it('cuts between characters, never inside a surrogate pair', () => {
    const cut = linkLabel(`https://a.com/${'😀'.repeat(100)}`);

    expect(Array.from(cut)).toHaveLength(80);
    expect(() => encodeURIComponent(cut)).not.toThrow();
  });
});

describe('urlMentionReference', () => {
  it('is the url reference of a canonical link, labeled by host and path', () => {
    expect(urlMentionReference('https://example.com/docs/a?x=1')).toEqual({
      type: 'url',
      label: 'example.com/docs/a',
      url: 'https://example.com/docs/a?x=1',
      source: 'special',
      size: null,
    });
  });
});
