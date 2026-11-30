/** A frame, key or counter the protocol refuses: tampered, replayed, out of range or sealed for another session. */
export class E2EECryptoError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'E2EECryptoError';
  }
}

/**
 * Why no secure session could be opened. `upgrade_required`: the desktop speaks a newer protocol than this page
 * (reloading fetches the matching page). `failed`: the desktop could not be reached or did not prove the identity
 * the QR code promised (a rotated key means the code has to be scanned again).
 */
export type E2EEHandshakeFailure = 'failed' | 'upgrade_required';

export class E2EEHandshakeError extends Error {
  readonly reason: E2EEHandshakeFailure;

  constructor(reason: E2EEHandshakeFailure, message: string, options?: ErrorOptions) {
    super(message, options);
    this.name = 'E2EEHandshakeError';
    this.reason = reason;
  }
}

/** Request bodies other than strings cannot be sealed in one frame; refusing is safer than sending them in the clear. */
export class E2EEUnsupportedRequestError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'E2EEUnsupportedRequestError';
  }
}
