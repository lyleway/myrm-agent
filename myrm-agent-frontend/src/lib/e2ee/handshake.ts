import { decodeUrlBase64, encodeUrlBase64 } from './base64';
import { E2EECryptoError, E2EEHandshakeError } from './errors';
import { NoiseInitiator } from './noise';
import { E2EE_HANDSHAKE_PATH, E2EE_PROLOGUE, E2EE_PROTOCOL_VERSION, type Transport } from './protocol';
import { E2EESession } from './session';

export type HandshakeOptions = {
  send?: Transport;
  /** Only for reproducing known vectors; a real handshake draws a fresh key every time. */
  ephemeralSecret?: Uint8Array;
};

type HandshakeReply = { data?: { type?: unknown; version?: unknown; msg?: unknown } };

/**
 * Opens a session with the desktop whose static key the QR code carried. The reply can only be sealed by the holder
 * of that key, so a completed handshake is also the proof that the page talks to the desktop it was paired with and
 * not to whatever sits in between. The session id arrives inside the encrypted reply.
 */
export async function performHandshake(
  baseUrl: string,
  serverKeyB64: string,
  { send = fetch, ephemeralSecret }: HandshakeOptions = {},
): Promise<E2EESession> {
  let serverKey: Uint8Array;
  let initiator: NoiseInitiator;
  let hello: Uint8Array;
  try {
    serverKey = decodeUrlBase64(serverKeyB64);
    initiator = new NoiseInitiator({ prologue: E2EE_PROLOGUE, responderStatic: serverKey, ephemeralSecret });
    hello = initiator.writeMessage();
  } catch (error) {
    throw new E2EEHandshakeError('failed', 'The desktop key in the link is not valid', { cause: error });
  }

  let response: Response;
  try {
    response = await send(`${baseUrl}${E2EE_HANDSHAKE_PATH}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ type: 'e2ee_hello', version: E2EE_PROTOCOL_VERSION, msg: encodeUrlBase64(hello) }),
    });
  } catch (error) {
    throw new E2EEHandshakeError('failed', 'Could not reach the desktop', { cause: error });
  }
  if (response.status === 426) {
    throw new E2EEHandshakeError('upgrade_required', 'The desktop requires a newer secure-connection protocol');
  }
  if (!response.ok) {
    throw new E2EEHandshakeError('failed', `The desktop refused the secure connection (${response.status})`);
  }

  try {
    const reply = ((await response.json()) as HandshakeReply).data;
    if (reply?.type !== 'e2ee_ready' || reply.version !== E2EE_PROTOCOL_VERSION || typeof reply.msg !== 'string') {
      throw new E2EECryptoError('Unexpected handshake reply');
    }
    const sessionId = new TextDecoder('utf-8', { fatal: true }).decode(
      initiator.readMessage(decodeUrlBase64(reply.msg)),
    );
    if (!sessionId) {
      throw new E2EECryptoError('Handshake reply carries no session');
    }
    return new E2EESession(sessionId, serverKey, initiator.split());
  } catch (error) {
    throw new E2EEHandshakeError('failed', 'The desktop did not prove the identity in the link', { cause: error });
  }
}
