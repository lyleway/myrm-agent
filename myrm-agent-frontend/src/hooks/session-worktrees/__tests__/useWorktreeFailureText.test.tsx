import { renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { WORKTREE_REASONS, type WorktreeFailure } from '@/services/sessionWorktreeTypes';
import type { MockLocale } from '@/test-utils/realIntl';

import { useWorktreeFailureText } from '../useWorktreeFailureText';

const state = vi.hoisted(() => ({ locale: 'en' as 'en' | 'zh' }));

vi.mock('use-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => state.locale));

const ALL_FAILURES: WorktreeFailure[] = [...WORKTREE_REASONS, 'failed'];

function textsIn(locale: MockLocale): Map<WorktreeFailure, string> {
  state.locale = locale;
  const { result } = renderHook(() => useWorktreeFailureText());
  return new Map(ALL_FAILURES.map((failure) => [failure, result.current(failure)]));
}

beforeEach(() => {
  state.locale = 'en';
});

describe('useWorktreeFailureText', () => {
  it.each(['en', 'zh'] as const)('has a sentence of its own in %s for every reason, never a bare key', (locale) => {
    for (const [failure, text] of textsIn(locale)) {
      expect(text, failure).toBeTruthy();
      expect(text, failure).not.toMatch(/^sessionWorktrees\./);
    }
  });

  it('leaves the plain sentence to the failures that name nothing', () => {
    const texts = textsIn('en');
    const generic = texts.get('failed');

    const sharing = ALL_FAILURES.filter((failure) => texts.get(failure) === generic);

    expect(sharing.sort()).toEqual(['error', 'failed']);
  });

  it('says the same thing for reasons the person cannot tell apart', () => {
    const texts = textsIn('en');

    expect(texts.get('network')).toBe(texts.get('timeout'));
    expect(texts.get('detached-head')).toBe(texts.get('invalid-branch'));
    expect(texts.get('chat-not-found')).toBe(texts.get('worktree-not-found'));
    expect(texts.get('network')).not.toBe(texts.get('auth-required'));
  });

  it('tells what to do next for the failures the person can fix', () => {
    const texts = textsIn('en');

    expect(texts.get('chat-busy')).toBe('The agent is still working. Wait for the reply to finish and try again.');
    expect(texts.get('gh-missing')).toBe('Install the GitHub CLI (gh) to open pull requests from here.');
    expect(texts.get('undelivered-work')).toBe(
      'The copy still has uncommitted files. Confirm that they can be discarded.',
    );
    expect(texts.get('unsupported-remote')).toBe(
      'Pushing over plain http is not supported. Use an https or ssh remote.',
    );
    expect(texts.get('lfs-unsupported')).toMatch(/terminal/i);
    expect(texts.get('unfinished-operation')).not.toBe(texts.get('detached-head'));
    expect(texts.get('unfinished-operation')).not.toBe(texts.get('failed'));
  });

  it('is written in both languages, not one language twice', () => {
    const english = textsIn('en');
    const chinese = textsIn('zh');

    for (const failure of ALL_FAILURES) {
      expect(chinese.get(failure), failure).not.toBe(english.get(failure));
    }
    expect(chinese.get('chat-busy')).toBe('Agent 还在工作。请等回复结束后重试。');
    expect(chinese.get('lfs-unsupported')).toContain('终端');
  });
});
