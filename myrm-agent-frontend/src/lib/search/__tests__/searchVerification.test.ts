import { describe, expect, it } from 'vitest';

import {
  isSearchCredentialsRejected,
  isSoftSearchServiceValidationFailure,
  searchVerificationFailureMessage,
} from '@/lib/search/searchVerification';

const REJECTED = { message: 'Search provider rejected the credentials', retriable: false, businessCode: '52004' };

describe('isSearchCredentialsRejected', () => {
  it.each([
    ['the business code the server gives a refused key', '52004', true],
    ['a search that found nothing', '52001', false],
    ['another code of the same family', '52002', false],
    ['no business code at all', undefined, false],
  ])('%s', (_case, businessCode, expected) => {
    expect(isSearchCredentialsRejected({ businessCode })).toBe(expected);
  });
});

describe('isSoftSearchServiceValidationFailure', () => {
  it('lets a refused key through although a retry would not help', () => {
    expect(REJECTED.retriable).toBe(false);
    expect(isSoftSearchServiceValidationFailure(REJECTED)).toBe(true);
  });

  it.each([
    ['an error the server marks retriable', { message: 'Search probe returned no results', retriable: true }],
    ['a quota the provider says is used up', { message: 'Quota exceeded for this month', retriable: false }],
    ['a rate limit', { message: 'Rate limit reached', retriable: false }],
    ['a provider that is temporarily unavailable', { message: 'Temporarily unavailable', retriable: false }],
  ])('lets %s through', (_case, result) => {
    expect(isSoftSearchServiceValidationFailure(result)).toBe(true);
  });

  it.each([
    ['a request the server found invalid', { message: 'API key is required when using tavily', retriable: false }],
    ['a failure with neither message nor retry flag', {}],
    ['a failure the server calls final and words as nothing soft', { message: 'Invalid request', retriable: false }],
  ])('does not let %s through', (_case, result) => {
    expect(isSoftSearchServiceValidationFailure(result)).toBe(false);
  });
});

describe('searchVerificationFailureMessage', () => {
  const t = (key: 'searchServiceCredentialsRejected' | 'searchServiceValidationFailed') => `t:${key}`;

  it('says a refused key in the interface language and never with the server sentence', () => {
    expect(searchVerificationFailureMessage(REJECTED, t)).toBe('t:searchServiceCredentialsRejected');
  });

  it('shows the server message of any other failure', () => {
    expect(
      searchVerificationFailureMessage({ message: 'Search probe returned no results', businessCode: '52001' }, t),
    ).toBe('Search probe returned no results');
  });

  it.each([[{}], [{ message: '' }], [{ message: undefined, businessCode: '52001' }]])(
    'names a failure that came without a message generically (%j)',
    (result) => {
      expect(searchVerificationFailureMessage(result, t)).toBe('t:searchServiceValidationFailed');
    },
  );
});
