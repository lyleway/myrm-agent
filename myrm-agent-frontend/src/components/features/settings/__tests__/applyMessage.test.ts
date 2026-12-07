import { renderHook } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { useApplyMessage } from '../retrieval/applyMessage';

// The global next-intl double answers with the bare key; this one also shows the values a text is filled with.
// One module-level function, because a translator that changes on every render re-runs the effects that depend on it.
const stableT = vi.hoisted(() =>
  Object.assign((key: string, values?: Record<string, string>) => (values ? `${key} ${JSON.stringify(values)}` : key), {
    has: (key: string) => key.trim().length > 0,
  }),
);
vi.mock('next-intl', () => ({ useTranslations: () => stableT }));

const localize = (message: string | undefined) => renderHook(() => useApplyMessage()).result.current(message);

describe('useApplyMessage', () => {
  it.each([undefined, ''])('shows nothing when the apply recorded no message (%j)', (message) => {
    expect(localize(message)).toBeUndefined();
  });

  it.each([
    ['Missing required fields', 'validationMessages.missingRequiredFields'],
    ['Network error', 'validationMessages.networkError'],
    ['Validation failed', 'validationMessages.validationFailed'],
  ])('translates the recorded outcome "%s"', (message, key) => {
    expect(localize(message)).toBe(key);
  });

  it('fills the success text with the dimension the provider reported', () => {
    expect(localize('Validation successful (dimension: 1024)')).toBe(
      'validationMessages.successWithDimension {"dimension":"1024"}',
    );
  });

  it('fills the failure text with the reason the provider gave', () => {
    expect(localize('Validation failed: Invalid API key')).toBe(
      'validationMessages.failedWithError {"error":"Invalid API key"}',
    );
  });

  it('shows any other message, such as the reason a request itself failed, as it was written', () => {
    expect(localize('Failed to fetch')).toBe('Failed to fetch');
  });

  it('keeps one translator across renders', () => {
    const { result, rerender } = renderHook(() => useApplyMessage());
    const first = result.current;

    rerender();

    expect(result.current).toBe(first);
  });
});
