import { describe, expect, it } from 'vitest';

import { ApiError, inferRetriable, inferSeverity, type ErrorSeverity } from '@/lib/api-error';

describe('inferRetriable by business code', () => {
  it.each([51004, 51005, 53002, 53004, 42901, 50008, 50003, 52001, 52002, 52003])(
    'says another try may succeed for %i, whatever the status',
    (code) => {
      expect(inferRetriable(400, code)).toBe(true);
    },
  );

  it.each([40001, 40101, 40301, 40401, 40901, 51003, 53003, 52004])(
    'says another try is pointless for %i, even when the status is a gateway error',
    (code) => {
      expect(inferRetriable(502, code)).toBe(false);
    },
  );

  it('says another try is pointless for a key the provider refused, though the status is a gateway error', () => {
    expect(inferRetriable(502, 52004)).toBe(false);
  });

  it('reads the code as `apiRequest` stores it, as a string', () => {
    expect(inferRetriable(502, '52004')).toBe(false);
    expect(inferRetriable(502, '52001')).toBe(true);
  });

  it('leaves a code it has no rule for to the status, so the refused-key rule is no catch-all', () => {
    expect(inferRetriable(502, 59999)).toBe(true);
    expect(inferRetriable(400, 59999)).toBe(false);
  });
});

describe('inferRetriable by status, when the response carried no code', () => {
  it.each([408, 429, 500, 502, 503, 504])('says another try may succeed for status %i', (status) => {
    expect(inferRetriable(status)).toBe(true);
  });

  it.each([200, 400, 401, 403, 404, 409])('says another try is pointless for status %i', (status) => {
    expect(inferRetriable(status)).toBe(false);
  });
});

describe('inferSeverity', () => {
  it.each<[number, ErrorSeverity]>([
    [40101, 'critical'],
    [40301, 'critical'],
    [53003, 'critical'],
    [51000, 'high'],
    [51999, 'high'],
    [52000, 'high'],
    [52004, 'high'],
    [52999, 'high'],
    [53001, 'high'],
    [53002, 'high'],
    [53004, 'high'],
    [42901, 'high'],
    [50008, 'high'],
    [40001, 'medium'],
    [40401, 'medium'],
    [40901, 'medium'],
    [50001, 'low'],
    [99999, 'low'],
  ])('rates business code %i as %s', (code, severity) => {
    expect(inferSeverity(500, code)).toBe(severity);
  });

  it.each<[number, ErrorSeverity]>([
    [401, 'critical'],
    [403, 'critical'],
    [500, 'high'],
    [503, 'high'],
    [429, 'high'],
    [408, 'high'],
    [400, 'medium'],
    [404, 'medium'],
    [200, 'low'],
    [302, 'low'],
  ])('rates status %i as %s when the response carried no code', (status, severity) => {
    expect(inferSeverity(status)).toBe(severity);
  });

  it('reads the code as `apiRequest` stores it, as a string', () => {
    expect(inferSeverity(200, '40101')).toBe('critical');
  });
});

describe('ApiError', () => {
  it('is an Error that falls back to the generic server code', () => {
    const error = new ApiError('boom');

    expect(error).toBeInstanceOf(Error);
    expect(error).toMatchObject({ name: 'ApiError', message: 'boom', code: 50001, details: [] });
    expect(error.replayRequest).toBeUndefined();
  });

  it('carries everything the backend said about the failure', () => {
    const error = new ApiError(
      'bad input',
      40001,
      [{ field: 'query', issue: 'empty' }],
      'trace-1',
      '40001',
      'medium',
      false,
      7,
    );

    expect(error).toMatchObject({
      message: 'bad input',
      code: 40001,
      details: [{ field: 'query', issue: 'empty' }],
      traceId: 'trace-1',
      businessCode: '40001',
      severity: 'medium',
      retriable: false,
      retryAfter: 7,
    });
  });
});
