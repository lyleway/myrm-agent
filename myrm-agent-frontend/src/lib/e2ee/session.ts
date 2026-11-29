import { decodeUrlBase64, encodeUrlBase64 } from './base64';
import { E2EECryptoError } from './errors';
import { associatedData, FRAME_VERSION, FrameReceiver, FrameSender, type FrameContext, type FrameKind } from './frames';
import type { TransportKeys } from './noise';

/**
 * One secure session with the desktop, held in memory only: the traffic keys die with the page, and the next page
 * load handshakes again. Frames leave as unpadded URL-safe base64, wrapped in a `{"v":2,"c":...}` envelope when
 * they travel as a body.
 */
export class E2EESession {
  private readonly sender: FrameSender;
  private readonly receiver: FrameReceiver;

  constructor(
    readonly sessionId: string,
    readonly serverPublicKey: Uint8Array,
    keys: TransportKeys,
  ) {
    this.sender = new FrameSender(keys.initiatorToResponder);
    this.receiver = new FrameReceiver(keys.responderToInitiator);
  }

  seal(kind: FrameKind, context: FrameContext, plaintext: Uint8Array): string {
    return encodeUrlBase64(this.sender.seal(plaintext, associatedData(kind, context)));
  }

  open(kind: FrameKind, context: FrameContext, wire: string): Uint8Array {
    return this.receiver.open(decodeUrlBase64(wire), associatedData(kind, context));
  }

  sealEnvelope(kind: FrameKind, context: FrameContext, plaintext: Uint8Array): string {
    return JSON.stringify({ v: FRAME_VERSION, c: this.seal(kind, context, plaintext) });
  }
}

/** The sealed frame inside a `{"v":2,"c":...}` envelope; any other shape or version is refused. */
export function parseEnvelope(raw: string): string {
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    throw new E2EECryptoError('Invalid E2EE envelope');
  }
  if (typeof parsed !== 'object' || parsed === null) {
    throw new E2EECryptoError('Invalid E2EE envelope');
  }
  const { v, c } = parsed as { v?: unknown; c?: unknown };
  if (v !== FRAME_VERSION || typeof c !== 'string' || c.length === 0) {
    throw new E2EECryptoError('Invalid E2EE envelope');
  }
  return c;
}
