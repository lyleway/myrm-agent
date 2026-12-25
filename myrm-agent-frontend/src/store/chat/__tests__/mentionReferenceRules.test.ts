/**
 * The pure rules of an @ mention: which references the typed text spells out, which selected references the text still
 * backs, and how the two lists merge.
 */
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { urlMentionReference } from '@/lib/chat/linkReference';
import type { AgentListItem } from '@/services/agent';
import type { MentionReference } from '@/store/chat/types';
import useAgentStore from '@/store/useAgentStore';
import { extractInlineMentionReferences, isReferenceTokenAlive, mergeMentionReferences } from '../mentionReferences';

const STAMP = '2026-01-01T00:00:00Z';

const agentItem = (id: string, name: string): AgentListItem => ({ id, name, created_at: STAMP, updated_at: STAMP });

const selected = (type: MentionReference['type'], fields: Partial<MentionReference> = {}): MentionReference => ({
  type,
  label: `@${type}`,
  source: 'special',
  size: null,
  viaText: true,
  ...fields,
});

describe('extractInlineMentionReferences', () => {
  beforeEach(() => {
    useAgentStore.setState({ agents: [agentItem('agent-1', 'Researcher')] });
  });

  afterEach(() => {
    useAgentStore.setState({ agents: [] });
  });

  it('spells the special tokens out as references of their own type', () => {
    const references = extractInlineMentionReferences('compare @staged with @diff across @codebase');

    expect(references.map((reference) => reference.type)).toEqual(['git_staged', 'git_diff', 'codebase']);
  });

  it('reads the value after the prefix of folder, url and wiki tokens', () => {
    const references = extractInlineMentionReferences('@folder:src/api @url:https://example.com/a @wiki:Graph');

    expect(references).toMatchObject([
      { type: 'workspace_folder', path: 'src/api', source: 'workspace' },
      { type: 'url', url: 'https://example.com/a' },
      { type: 'wiki_concept', conceptName: 'Graph', source: 'wiki' },
    ]);
  });

  it('ignores a prefix that has nothing after it', () => {
    expect(extractInlineMentionReferences('@folder: @url: @wiki:')).toEqual([]);
  });

  it('turns a path with a line range into a workspace file reference', () => {
    const references = extractInlineMentionReferences('@src/a.ts:10-20 @src/b.ts:7');

    expect(references).toMatchObject([
      { type: 'workspace_file', path: 'src/a.ts', startLine: 10, endLine: 20 },
      { type: 'workspace_file', path: 'src/b.ts', startLine: 7, endLine: 7 },
    ]);
  });

  it('reads a reversed range in ascending order and skips one beyond safe integers', () => {
    const references = extractInlineMentionReferences('@src/a.ts:20-10 @src/b.ts:99999999999999999999');

    expect(references).toMatchObject([{ path: 'src/a.ts', startLine: 10, endLine: 20 }]);
    expect(references).toHaveLength(1);
  });

  describe('links typed as @ tokens', () => {
    it.each([
      ['@https://example.com/docs', 'https://example.com/docs', 'example.com/docs'],
      ['@HTTP://Example.com', 'http://example.com/', 'example.com'],
      ['@url:HTTPS://Example.com/a?x=1', 'https://example.com/a?x=1', 'example.com/a'],
      ['see @https://example.com/a.', 'https://example.com/a', 'example.com/a'],
      ['(@url:https://example.com/a)', 'https://example.com/a', 'example.com/a'],
    ])('reads %s as the url reference of the canonical address', (input, url, label) => {
      expect(extractInlineMentionReferences(input)).toEqual([
        { type: 'url', label, url, source: 'special', size: null },
      ]);
    });

    it('reads a web address with a port as an address, not as a path and a line number', () => {
      const references = extractInlineMentionReferences('@http://localhost:3000 @https://example.com:8080/app');

      expect(references.map((reference) => reference.type)).toEqual(['url', 'url']);
      expect(references.map((reference) => reference.url)).toEqual([
        'http://localhost:3000/',
        'https://example.com:8080/app',
      ]);
    });

    it('still reads a path with a line range as a file reference', () => {
      expect(extractInlineMentionReferences('@src/http.ts:10')).toMatchObject([
        { type: 'workspace_file', path: 'src/http.ts', startLine: 10 },
      ]);
    });

    it('labels a long address by a short host and path, so the label never outgrows the request field', () => {
      const [reference] = extractInlineMentionReferences(`@url:https://example.com/${'a'.repeat(600)}`);

      expect(Array.from(reference?.label ?? '')).toHaveLength(80);
      expect(reference?.url).toBe(`https://example.com/${'a'.repeat(600)}`);
    });

    it.each([
      ['a file address', '@url:file:///etc/passwd'],
      ['an address without a scheme', '@url:example.com/a'],
      ['a script address', '@url:javascript:alert(1)'],
      ['a scheme alone', '@https://'],
      ['an address beyond the length cap', `@url:https://example.com/${'a'.repeat(4100)}`],
    ])('makes no reference of %s', (_name, input) => {
      expect(extractInlineMentionReferences(input)).toEqual([]);
    });

    it('agrees with a link dropped on the composer: one address is one reference however it got there', () => {
      const dropped = urlMentionReference('https://example.com/docs');

      expect(mergeMentionReferences([dropped], extractInlineMentionReferences('@https://example.com/docs'))).toEqual([
        dropped,
      ]);
      expect(
        mergeMentionReferences([dropped], extractInlineMentionReferences('@url:HTTPS://EXAMPLE.com/docs.')),
      ).toEqual([dropped]);
    });

    it('cites an address typed twice once', () => {
      const references = extractInlineMentionReferences('@https://a.com/x and @url:https://a.com/x');

      expect(mergeMentionReferences([], references)).toHaveLength(1);
    });
  });

  it('resolves a bare token to the agent whose id or name it spells, ignoring case', () => {
    const references = extractInlineMentionReferences('@researcher @AGENT-1 @stranger');

    expect(references).toMatchObject([
      { type: 'agent', label: '@researcher', fileId: 'agent-1', source: 'agent' },
      { type: 'agent', label: '@AGENT-1', fileId: 'agent-1', source: 'agent' },
    ]);
    expect(references).toHaveLength(2);
  });
});

describe('isReferenceTokenAlive', () => {
  it.each<[string, MentionReference, string, boolean]>([
    ['a reference that never came from text', selected('workspace_file', { viaText: false, path: 'a.ts' }), '', true],
    ['an agent whose label is in the text', selected('agent', { label: '@Researcher' }), 'ask @Researcher', true],
    ['an agent whose label was deleted', selected('agent', { label: '@Researcher' }), 'ask someone', false],
    ['a wiki concept in the text', selected('wiki_concept', { conceptName: 'Graph' }), '@wiki:Graph', true],
    ['a wiki concept that was deleted', selected('wiki_concept', { conceptName: 'Graph' }), '@wiki:Other', false],
    ['a wiki reference without a concept name', selected('wiki_concept'), 'see @wiki:', true],
    ['a prior chat in the text', selected('prior_chat', { label: '@chat:Plan' }), 'recall @chat:Plan', true],
    ['a prior chat that was deleted', selected('prior_chat', { label: '@chat:Plan' }), 'recall', false],
    ['a folder in the text', selected('workspace_folder', { path: 'src' }), 'in @folder:src', true],
    ['a folder without a path', selected('workspace_folder'), '@folder:', false],
    ['a file in the text', selected('workspace_file', { path: 'src/a.ts' }), 'open @src/a.ts', true],
    ['a file without a path', selected('workspace_file'), '@src/a.ts', false],
    ['a url in the text', selected('url', { url: 'https://x.dev' }), 'read @url:https://x.dev', true],
    ['a url without an address', selected('url'), '@url:', false],
    ['staged changes in the text', selected('git_staged'), 'review @staged', true],
    ['staged changes that were deleted', selected('git_staged'), 'review', false],
    ['a diff in the text', selected('git_diff'), 'review @diff', true],
    ['a diff that was deleted', selected('git_diff'), 'review', false],
    ['the codebase in the text', selected('codebase'), 'search @codebase', true],
    ['the codebase that was deleted', selected('codebase'), 'search', false],
    ['an uploaded file, which has no token to delete', selected('uploaded_file'), 'no tokens here', true],
  ])('%s', (_name, reference, input, expected) => {
    expect(isReferenceTokenAlive(reference, input)).toBe(expected);
  });
});

describe('mergeMentionReferences', () => {
  const file = (startLine?: number): MentionReference => ({
    type: 'workspace_file',
    label: '@a.ts',
    path: 'a.ts',
    source: 'workspace',
    size: null,
    startLine,
    endLine: startLine,
  });

  it('keeps the selected references first and drops a reference the text spells again', () => {
    expect(mergeMentionReferences([file()], [file(), file(3)])).toEqual([file(), file(3)]);
  });

  it('keeps two ranges of one file apart', () => {
    expect(mergeMentionReferences([file(1)], [file(2)])).toEqual([file(1), file(2)]);
  });
});
