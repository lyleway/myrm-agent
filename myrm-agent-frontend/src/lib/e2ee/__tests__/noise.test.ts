import { randomBytes as nobleRandomBytes, x25519PublicKey, x25519SharedSecret } from '@/lib/e2ee/curve';
import { describe, expect, it } from 'vitest';
import { E2EECryptoError } from '../errors';
import { aeadOpen, aeadSeal, NoiseInitiator } from '../noise';
import { fromHex, HANDSHAKE_VECTOR, toHex, TRANSPORT_VECTOR } from './e2eeVectors';
import { NoiseResponderDouble } from './noiseResponderDouble';

const PROLOGUE = new TextEncoder().encode('test-prologue');

function officialInitiator(): NoiseInitiator {
  return new NoiseInitiator({
    prologue: fromHex(HANDSHAKE_VECTOR.prologue),
    responderStatic: fromHex(HANDSHAKE_VECTOR.responder_static_public),
    ephemeralSecret: fromHex(HANDSHAKE_VECTOR.initiator_ephemeral_secret),
  });
}

function officialResponder(): NoiseResponderDouble {
  return new NoiseResponderDouble(
    fromHex(HANDSHAKE_VECTOR.prologue),
    fromHex(HANDSHAKE_VECTOR.responder_static_secret),
    fromHex(HANDSHAKE_VECTOR.responder_ephemeral_secret),
  );
}

function keyPair(): { secret: Uint8Array; publicKey: Uint8Array } {
  const secret = nobleRandomBytes(32);
  return { secret, publicKey: x25519PublicKey(secret) };
}

describe('the official Noise_NK vector', () => {
  const [first, second] = HANDSHAKE_VECTOR.messages;

  it('is reproduced message by message, down to the handshake hash', () => {
    const initiator = officialInitiator();

    expect(toHex(initiator.writeMessage(fromHex(first.payload)))).toBe(first.ciphertext);
    expect(toHex(initiator.readMessage(fromHex(second.ciphertext)))).toBe(second.payload);
    expect(toHex(initiator.handshakeHash)).toBe(HANDSHAKE_VECTOR.handshake_hash);
  });

  it('yields the transport keys of the vector, and the transport messages follow from them', () => {
    const initiator = officialInitiator();
    initiator.writeMessage(fromHex(first.payload));
    initiator.readMessage(fromHex(second.ciphertext));
    const keys = initiator.split();

    expect(toHex(keys.initiatorToResponder)).toBe(TRANSPORT_VECTOR.key_initiator_to_responder);
    expect(toHex(keys.responderToInitiator)).toBe(TRANSPORT_VECTOR.key_responder_to_initiator);
    const counters = [0, 0];
    HANDSHAKE_VECTOR.messages.slice(2).forEach((message, index) => {
      const direction = index % 2;
      const key = direction === 0 ? keys.initiatorToResponder : keys.responderToInitiator;
      const counter = counters[direction] as number;
      expect(toHex(aeadSeal(key, counter, new Uint8Array(0), fromHex(message.payload)))).toBe(message.ciphertext);
      expect(toHex(aeadOpen(key, counter, new Uint8Array(0), fromHex(message.ciphertext)))).toBe(message.payload);
      counters[direction] = counter + 1;
    });
  });

  it('is also what the responder double produces, which is what lets it stand in for the daemon', () => {
    const responder = officialResponder();

    expect(toHex(responder.readMessage(fromHex(first.ciphertext)))).toBe(first.payload);
    expect(toHex(responder.writeMessage(fromHex(second.payload)))).toBe(second.ciphertext);
    expect(toHex(responder.handshakeHash)).toBe(HANDSHAKE_VECTOR.handshake_hash);
    expect(toHex(responder.split().initiatorToResponder)).toBe(TRANSPORT_VECTOR.key_initiator_to_responder);
  });
});

describe('a handshake', () => {
  it('derives the same keys on both sides and carries the payloads', () => {
    const { secret, publicKey } = keyPair();
    const initiator = new NoiseInitiator({ prologue: PROLOGUE, responderStatic: publicKey });
    const responder = new NoiseResponderDouble(PROLOGUE, secret);

    expect(
      new TextDecoder().decode(responder.readMessage(initiator.writeMessage(new TextEncoder().encode('hi')))),
    ).toBe('hi');
    expect(
      new TextDecoder().decode(initiator.readMessage(responder.writeMessage(new TextEncoder().encode('id')))),
    ).toBe('id');

    expect(initiator.split()).toEqual(responder.split());
    expect(toHex(initiator.handshakeHash)).toBe(toHex(responder.handshakeHash));
  });

  it('draws a fresh ephemeral key every time, so two handshakes to one daemon never share keys', () => {
    const { secret, publicKey } = keyPair();
    const keys = [0, 1].map(() => {
      const initiator = new NoiseInitiator({ prologue: PROLOGUE, responderStatic: publicKey });
      const responder = new NoiseResponderDouble(PROLOGUE, secret);
      responder.readMessage(initiator.writeMessage());
      initiator.readMessage(responder.writeMessage(new Uint8Array(0)));
      return toHex(initiator.split().initiatorToResponder);
    });

    expect(keys[0]).not.toBe(keys[1]);
  });

  it('is answered only by the key it was pinned to: another key cannot even read the first message', () => {
    const initiator = new NoiseInitiator({ prologue: PROLOGUE, responderStatic: keyPair().publicKey });
    const impostor = new NoiseResponderDouble(PROLOGUE, keyPair().secret);

    expect(() => impostor.readMessage(initiator.writeMessage())).toThrow();
  });

  it('does not accept a reply that was sealed for some other handshake', () => {
    const initiator = new NoiseInitiator({ prologue: PROLOGUE, responderStatic: keyPair().publicKey });
    initiator.writeMessage();

    expect(() => initiator.readMessage(fromHex(HANDSHAKE_VECTOR.messages[1]?.ciphertext ?? ''))).toThrow(
      E2EECryptoError,
    );
  });

  it('does not complete under a different prologue', () => {
    const initiator = new NoiseInitiator({
      prologue: new TextEncoder().encode('myrm-remote-e2ee/3'),
      responderStatic: fromHex(HANDSHAKE_VECTOR.responder_static_public),
      ephemeralSecret: fromHex(HANDSHAKE_VECTOR.initiator_ephemeral_secret),
    });
    initiator.writeMessage();

    expect(() => initiator.readMessage(fromHex(HANDSHAKE_VECTOR.messages[1]?.ciphertext ?? ''))).toThrow(
      E2EECryptoError,
    );
  });

  it.each([0, 31, 32, 47, 60])('does not authenticate a reply with byte %i flipped', (position) => {
    const initiator = officialInitiator();
    initiator.writeMessage(fromHex(HANDSHAKE_VECTOR.messages[0]?.payload ?? ''));
    const reply = fromHex(HANDSHAKE_VECTOR.messages[1]?.ciphertext ?? '');
    reply[position % reply.length] = (reply[position % reply.length] ?? 0) ^ 1;

    expect(() => initiator.readMessage(reply)).toThrow(E2EECryptoError);
  });

  it('refuses a low-order ephemeral key in the reply instead of deriving keys from it', () => {
    const initiator = officialInitiator();
    initiator.writeMessage();

    expect(() => initiator.readMessage(new Uint8Array(48))).toThrow('Invalid public key');
  });

  it('refuses a reply that cannot hold a key and a tag', () => {
    const initiator = officialInitiator();
    initiator.writeMessage();

    expect(() => initiator.readMessage(new Uint8Array(47))).toThrow('Invalid handshake message');
  });

  it('refuses a pinned key of the wrong length', () => {
    expect(() => new NoiseInitiator({ prologue: PROLOGUE, responderStatic: new Uint8Array(31) })).toThrow(
      'Invalid public key',
    );
  });

  it('keeps to its two messages, in order', () => {
    const initiator = officialInitiator();

    expect(() => initiator.readMessage(new Uint8Array(48))).toThrow('out of order');
    expect(() => initiator.split()).toThrow('not finished');
    initiator.writeMessage();
    expect(() => initiator.writeMessage()).toThrow('out of order');
  });

  it('puts the ephemeral key and a tag around the payload', () => {
    const initiator = officialInitiator();

    expect(initiator.writeMessage().length).toBe(32 + 16);
  });
});

describe('the AEAD counter', () => {
  const key = new Uint8Array(32).fill(7);
  const ad = new Uint8Array([1, 2, 3]);

  it.each([-1, 2 ** 53, 1.5, Number.NaN])('refuses the counter %s', (counter) => {
    expect(() => aeadSeal(key, counter, ad, new Uint8Array(1))).toThrow('Counter out of range');
  });

  it('keeps counters apart: a frame opens under its own counter only', () => {
    const sealed = aeadSeal(key, 5, ad, new Uint8Array([9]));

    expect(aeadOpen(key, 5, ad, sealed)).toEqual(new Uint8Array([9]));
    expect(() => aeadOpen(key, 6, ad, sealed)).toThrow('Decryption failed');
  });

  it('binds the associated data', () => {
    const sealed = aeadSeal(key, 0, ad, new Uint8Array([9]));

    expect(() => aeadOpen(key, 0, new Uint8Array([1, 2, 4]), sealed)).toThrow('Decryption failed');
  });
});
