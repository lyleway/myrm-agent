import { describe, expect, it } from 'vitest';

import { inferRetriable } from '@/lib/api-error';

describe('inferRetriable for the external-service business codes of a search', () => {
  it.each([52001, 52002, 52003])('says another try may succeed for %i', (code) => {
    expect(inferRetriable(502, code)).toBe(true);
  });

  it('says another try is pointless for a key the provider refused, though the status is a gateway error', () => {
    expect(inferRetriable(502, 52004)).toBe(false);
  });

  it('reads the code as `apiRequest` stores it, as a string', () => {
    expect(inferRetriable(502, '52004')).toBe(false);
    expect(inferRetriable(502, '52001')).toBe(true);
  });

  it('falls back to the status when the response carried no code', () => {
    expect(inferRetriable(502)).toBe(true);
  });

  it('leaves a code it has no rule for to the status, so the refused-key rule is no catch-all', () => {
    expect(inferRetriable(502, 59999)).toBe(true);
    expect(inferRetriable(400, 59999)).toBe(false);
  });
});
