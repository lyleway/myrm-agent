/**
 * [INPUT]
 * - MentionReference (store/chat/types/messages)
 *
 * [OUTPUT]
 * - normalizeLinks: The web addresses among some candidate texts, canonical, without repeats, capped for one message.
 * - linkLabel: The short text a link's chip shows: host and path.
 * - urlMentionReference: The `url` reference a link becomes.
 *
 * [POS]
 * The one reading of "a link the user hands the composer", shared by what is dragged in and what is typed as
 * `@https://…` or `@url:…`, so both produce the same reference for the same address.
 */

import type { MentionReference } from '@/store/chat/types/messages';

/** The server reads the first ten references of a message, so a drop never adds more at once. */
const MAX_LINKS = 10;
/** The request field's cap on a reference address. */
const MAX_LINK_CHARS = 4096;
/** A chip is one line: the label is cut here, ellipsis included. */
const MAX_LABEL_CHARS = 80;

const SENTENCE_END = new Set(['.', ',', ';', ':', '!', '?', "'", '"', '。', '，', '、', '；', '：', '！', '？']);
const OPENER_OF: Readonly<Record<string, string>> = { ')': '(', ']': '[', '}': '{' };
const CONTROL_CHARS = /\p{Cc}/u;

const countOf = (text: string, char: string): number => text.split(char).length - 1;

/** Punctuation after a link belongs to the sentence around it, a closing bracket only when no opening one matches. */
function stripSentenceEnd(text: string): string {
  let end = text.length;
  while (end > 0) {
    const last = text.charAt(end - 1);
    const opener = OPENER_OF[last];
    if (opener !== undefined) {
      const body = text.slice(0, end);
      if (countOf(body, last) <= countOf(body, opener)) {
        break;
      }
    } else if (!SENTENCE_END.has(last)) {
      break;
    }
    end -= 1;
  }
  return text.slice(0, end);
}

/** The address in its canonical form, or null when the text is not an `http(s)` link within the length cap. */
function canonicalLink(candidate: string): string | null {
  let url: URL;
  try {
    url = new URL(stripSentenceEnd(candidate.trim()));
  } catch {
    return null;
  }
  if (url.protocol !== 'http:' && url.protocol !== 'https:') {
    return null;
  }
  return url.href.length <= MAX_LINK_CHARS ? url.href : null;
}

export function normalizeLinks(candidates: Iterable<string>): string[] {
  const links = new Set<string>();
  for (const candidate of candidates) {
    const link = canonicalLink(candidate);
    if (link) {
      links.add(link);
    }
    if (links.size === MAX_LINKS) {
      break;
    }
  }
  return [...links];
}

/** A path as people read it: percent-escapes undone unless that would leave malformed text or a control character. */
function readablePath(pathname: string): string {
  try {
    const decoded = decodeURI(pathname);
    return CONTROL_CHARS.test(decoded) ? pathname : decoded;
  } catch {
    return pathname;
  }
}

export function linkLabel(link: string): string {
  const { host, pathname } = new URL(link);
  const label = `${host}${pathname === '/' ? '' : readablePath(pathname)}`;
  const chars = Array.from(label);
  return chars.length <= MAX_LABEL_CHARS ? label : `${chars.slice(0, MAX_LABEL_CHARS - 1).join('')}…`;
}

/** `link` is a canonical address from `normalizeLinks`. */
export function urlMentionReference(link: string): MentionReference {
  return { type: 'url', label: linkLabel(link), url: link, source: 'special', size: null };
}
