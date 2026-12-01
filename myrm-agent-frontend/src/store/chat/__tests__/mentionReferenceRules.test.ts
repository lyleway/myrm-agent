/**
 * The pure rules of an @ mention: which references the typed text spells out, which selected references the text still
 * backs, and how the two lists merge.
 */
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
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
