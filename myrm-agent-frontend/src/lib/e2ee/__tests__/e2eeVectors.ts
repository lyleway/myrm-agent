import vectors from '@shared/config/e2ee_noise_vectors.json';
import { FrameReceiver, FrameSender } from '../frames';
import type { TransportKeys } from '../noise';
import { E2EESession } from '../session';

/**
 * The vectors both implementations are held to (`shared/config/e2ee_noise_vectors.json`): the handshake is the
 * official cacophony `Noise_NK_25519_ChaChaPoly_SHA256` entry; the transport frames were produced by the server.
 */
export const HANDSHAKE_VECTOR = vectors.handshake;
export const TRANSPORT_VECTOR = vectors.transport;

export function fromHex(hex: string): Uint8Array {
  const bytes = new Uint8Array(hex.length / 2);
  for (let i = 0; i < bytes.length; i += 1) {
    bytes[i] = Number.parseInt(hex.slice(i * 2, i * 2 + 2), 16);
  }
  return bytes;
}

export function toHex(bytes: Uint8Array): string {
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('');
}

export function vectorTransportKeys(): TransportKeys {
  return {
    initiatorToResponder: fromHex(TRANSPORT_VECTOR.key_initiator_to_responder),
    responderToInitiator: fromHex(TRANSPORT_VECTOR.key_responder_to_initiator),
  };
}

/** A browser session on the vector keys together with the frame state of the desktop at the other end. */
export function vectorSessionPair(): {
  session: E2EESession;
  desktop: { sender: FrameSender; receiver: FrameReceiver };
} {
  const keys = vectorTransportKeys();
  return {
    session: new E2EESession('vector-session', fromHex(HANDSHAKE_VECTOR.responder_static_public), keys),
    desktop: {
      sender: new FrameSender(keys.responderToInitiator),
      receiver: new FrameReceiver(keys.initiatorToResponder),
    },
  };
}
