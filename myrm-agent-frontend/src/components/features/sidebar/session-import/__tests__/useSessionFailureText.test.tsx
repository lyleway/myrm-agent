import { renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { SESSION_FAILURES, type SessionFailure } from '@/services/agentSessionTypes';
import type { MockLocale } from '@/test-utils/realIntl';

import { useSessionFailureText } from '../useSessionFailureText';

const state = vi.hoisted(() => ({ locale: 'en' as 'en' | 'zh' }));

vi.mock('next-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => state.locale));

const ALL_FAILURES: SessionFailure[] = [...SESSION_FAILURES, 'failed'];

function textsIn(locale: MockLocale): Map<SessionFailure, string> {
  state.locale = locale;
  const { result } = renderHook(() => useSessionFailureText());
  return new Map(ALL_FAILURES.map((failure) => [failure, result.current(failure)]));
}

beforeEach(() => {
  state.locale = 'en';
});

describe('useSessionFailureText', () => {
  it.each(['en', 'zh'] as const)('has a sentence of its own in %s for every reason, never a bare key', (locale) => {
    for (const [failure, text] of textsIn(locale)) {
      expect(text, failure).toBeTruthy();
      expect(text, failure).not.toMatch(/^chat\.import\./);
    }
  });

  it('keeps the plain sentence for the failures that name nothing, and tells every reason apart', () => {
    const texts = textsIn('en');
    const generic = texts.get('failed');

    const sharing = ALL_FAILURES.filter((failure) => texts.get(failure) === generic);

    expect(sharing).toEqual(['failed']);
    expect(new Set(texts.values()).size).toBe(ALL_FAILURES.length);
  });

  it('tells what to do next for the failures the person can fix', () => {
    const texts = textsIn('en');

    expect(texts.get('folder_required')).toBe('Choose the project folder first.');
    expect(texts.get('source_unavailable')).toBe(
      "Couldn't read the agent's saved conversations. Check that it is installed and signed in, then try again.",
    );
    expect(texts.get('in_use_by_task')).toBe(
      "A task is continuing this conversation, so it can't be brought into a chat.",
    );
  });

  it('is written in both languages, not one language twice', () => {
    const english = textsIn('en');
    const chinese = textsIn('zh');

    for (const failure of ALL_FAILURES) {
      expect(chinese.get(failure), failure).not.toBe(english.get(failure));
    }
    expect(chinese.get('folder_required')).toBe('请先选择项目文件夹。');
  });
});
