import { describe, expect, it } from 'vitest';

import {
  buildApprovalDecision,
  extractDirectoryGrantOptimistic,
  resumeDecisionsIncludeDirectoryGrant,
} from '@/lib/approval/approvalDecision';

/** A folder as the card offers it: the path the server opens, and the text the card shows for it. */
const offer = (path: string, writable: boolean) => ({ path, writable, displayPath: path });

describe('buildApprovalDecision', () => {
  it('builds approve decisions with extensions', () => {
    expect(buildApprovalDecision('approve')).toEqual({
      type: 'approve',
      args: undefined,
      feedback: undefined,
      extensions: { allowAlways: false },
    });
  });

  it('builds reject decisions with feedback and domain allow', () => {
    expect(
      buildApprovalDecision('reject', {
        feedback: 'Batch rejected by user',
        allow_domain: true,
      }),
    ).toEqual({
      type: 'reject',
      args: undefined,
      feedback: 'Batch rejected by user',
      extensions: { allowAlways: false, allowDomain: true },
    });
  });

  it('forwards structured allow_always extensions', () => {
    expect(
      buildApprovalDecision('approve', {
        allow_always: { tool: true, args: true },
      }),
    ).toEqual({
      type: 'approve',
      args: undefined,
      feedback: undefined,
      extensions: { allowAlways: { tool: true, args: true } },
    });
  });

  it('forwards ttl_seconds in extensions as ttlSeconds', () => {
    expect(
      buildApprovalDecision('approve', {
        allow_always: { tool: true, pattern: true },
        ttl_seconds: 3600,
      }),
    ).toEqual({
      type: 'approve',
      args: undefined,
      feedback: undefined,
      extensions: {
        allowAlways: { tool: true, pattern: true },
        ttlSeconds: 3600,
      },
    });
  });

  it('automatically extracts ttlSeconds from allow_always object when ttl_seconds not explicitly passed', () => {
    expect(
      buildApprovalDecision('approve', {
        allow_always: { tool: true, duration: '15m', ttl_seconds: 900 },
      }),
    ).toEqual({
      type: 'approve',
      args: undefined,
      feedback: undefined,
      extensions: {
        allowAlways: { tool: true, duration: '15m', ttl_seconds: 900 },
        ttlSeconds: 900,
      },
    });
  });

  it('builds edit decisions with edited args', () => {
    expect(
      buildApprovalDecision('edit', {
        edited_args: { ref: 'e2' },
        allow_always: true,
      }),
    ).toEqual({
      type: 'edit',
      args: { ref: 'e2' },
      feedback: undefined,
      extensions: { allowAlways: true },
    });
  });

  it('includes guidance when provided', () => {
    const result = buildApprovalDecision('approve', {
      guidance: 'Use production API',
    });
    expect(result.guidance).toBe('Use production API');
  });

  it('omits guidance when empty', () => {
    const result = buildApprovalDecision('approve', { guidance: '' });
    expect(result.guidance).toBeUndefined();
  });

  it('omits guidance when not provided', () => {
    const result = buildApprovalDecision('approve');
    expect(result.guidance).toBeUndefined();
  });

  it('detects directory grant in resume decisions', () => {
    expect(
      resumeDecisionsIncludeDirectoryGrant([
        buildApprovalDecision('approve', { grant_directories: [offer('/tmp', false)] }),
      ]),
    ).toBe(true);
    expect(resumeDecisionsIncludeDirectoryGrant([buildApprovalDecision('approve')])).toBe(false);
    expect(resumeDecisionsIncludeDirectoryGrant([buildApprovalDecision('reject')])).toBe(false);
  });

  it('sends every folder the card offered with the grant flag, and nothing when none was chosen', () => {
    const folders = [offer('/tmp/a', false), offer('/tmp/b', true)];

    expect(buildApprovalDecision('approve', { grant_directories: folders }).extensions).toMatchObject({
      grantDirectory: true,
      grantDirectories: [
        { path: '/tmp/a', writable: false },
        { path: '/tmp/b', writable: true },
      ],
    });
    const none = buildApprovalDecision('approve', { grant_directories: [] }).extensions;
    expect(none.grantDirectory).toBeUndefined();
    expect(none.grantDirectories).toBeUndefined();
  });

  it('sends the path the server opens, never the text the card shows for it', () => {
    const folder = { path: '/tmp/docs\u202Etxt', writable: false, displayPath: '/tmp/docs\\u{202E}txt' };

    expect(buildApprovalDecision('approve', { grant_directories: [folder] }).extensions.grantDirectories).toEqual([
      { path: '/tmp/docs\u202Etxt', writable: false },
    ]);
  });

  it('extracts every optimistic root from the approved grant decisions only, once per folder', () => {
    expect(
      extractDirectoryGrantOptimistic([
        buildApprovalDecision('approve', {
          grant_directories: [offer('/tmp/proj', true), offer('/tmp/ref', false)],
        }),
        buildApprovalDecision('approve', { grant_directories: [offer('/tmp/proj', true)] }),
        buildApprovalDecision('edit', { grant_directories: [offer('/tmp/edited', true)] }),
        buildApprovalDecision('reject', { grant_directories: [offer('/tmp/never', true)] }),
      ]),
    ).toEqual([
      { path: '/tmp/proj', writable: true, source: 'path_ask_grant' },
      { path: '/tmp/ref', writable: false, source: 'path_ask_grant' },
    ]);
    expect(extractDirectoryGrantOptimistic([buildApprovalDecision('approve')])).toEqual([]);
  });

  it('binds action_digest in root and extensions for spend protection', () => {
    const testDigest = 'f8a4e321bc7d901234567890abcdef1234567890abcdef1234567890abcdef12';
    const decision = buildApprovalDecision('approve', {
      action_digest: testDigest,
    });
    expect(decision.action_digest).toBe(testDigest);
    expect(decision.actionDigest).toBe(testDigest);
    expect(decision.extensions.actionDigest).toBe(testDigest);
    expect(decision.extensions.action_digest).toBe(testDigest);
  });
});
