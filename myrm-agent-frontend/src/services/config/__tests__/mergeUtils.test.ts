import { describe, expect, it } from 'vitest';
import { threeWayMerge } from '@/services/config/mergeUtils';
import { CURRENT_RETRIEVAL_VALUE, RETIRED_RETRIEVAL_VALUE } from './retiredRetrievalValue';

describe('threeWayMerge', () => {
  it('merges additive server fields when base is missing', () => {
    const local = { a: 1 };
    const server = { a: 1, b: 2 };
    const result = threeWayMerge(null, local, server);
    expect(result.hasConflict).toBe(false);
    expect(result.merged).toEqual({ a: 1, b: 2 });
  });

  it('flags same-field divergence', () => {
    const base = { a: 1 };
    const local = { a: 2 };
    const server = { a: 3 };
    const result = threeWayMerge(base, local, server);
    expect(result.hasConflict).toBe(true);
  });

  it('auto-merges independent field edits', () => {
    const base = { a: 1, b: 1 };
    const local = { a: 2, b: 1 };
    const server = { a: 1, b: 3 };
    const result = threeWayMerge(base, local, server);
    expect(result.hasConflict).toBe(false);
    expect(result.merged).toEqual({ a: 2, b: 3 });
  });
});

describe('threeWayMerge: fields the startup normalization removed', () => {
  const stored = RETIRED_RETRIEVAL_VALUE as Record<string, unknown>;
  const normalized = CURRENT_RETRIEVAL_VALUE as Record<string, unknown>;

  it('does not bring a removed field back while the server still holds the value the base had', () => {
    const result = threeWayMerge(stored, normalized, stored);

    expect(result.hasConflict).toBe(false);
    expect(result.merged).toEqual(normalized);
  });

  it('takes a change the server made to another field and still leaves the removed ones out', () => {
    const result = threeWayMerge(stored, normalized, { ...stored, embeddingAppliedAt: 2 });

    expect(result.hasConflict).toBe(false);
    expect(result.merged).toEqual({ ...normalized, embeddingAppliedAt: 2 });
  });
});
