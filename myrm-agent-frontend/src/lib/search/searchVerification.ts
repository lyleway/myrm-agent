import type { ValidationResult } from '@/store/config/types';

/** The server's business code for a search probe the provider answered by turning the credentials away. */
const SEARCH_CREDENTIALS_REJECTED_CODE = '52004';

/** A failure the provider words as a limit or an outage, whatever status the request came back with. */
const softSearchServiceValidationFailurePatterns =
  /quota exceeded|apiconnectionerror|rate limit|service unavailable|temporarily unavailable/i;

/** Whether a failed search verification is the provider refusing the credentials, as opposed to any other failure. */
export const isSearchCredentialsRejected = (result: Pick<ValidationResult, 'businessCode'>): boolean =>
  result.businessCode === SEARCH_CREDENTIALS_REJECTED_CODE;

/**
 * Whether a failed verification still lets the configuration be saved or enabled. An outage or a limit says nothing
 * final about the configuration, and a refused key is only what the provider answered this once (a provider can also
 * answer 403 for the caller's network), so the user decides whether to change it.
 */
export const isSoftSearchServiceValidationFailure = (
  result: Pick<ValidationResult, 'message' | 'retriable' | 'businessCode'>,
): boolean =>
  isSearchCredentialsRejected(result) ||
  result.retriable === true ||
  softSearchServiceValidationFailurePatterns.test(result.message ?? '');

/** What a failed search verification tells the user: the interface's own sentence for a refused key, else the server's. */
export const searchVerificationFailureMessage = (
  result: Pick<ValidationResult, 'message' | 'businessCode'>,
  t: (key: 'searchServiceCredentialsRejected' | 'searchServiceValidationFailed') => string,
): string =>
  isSearchCredentialsRejected(result)
    ? t('searchServiceCredentialsRejected')
    : result.message || t('searchServiceValidationFailed');
