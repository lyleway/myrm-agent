import { describe, expect, it } from 'vitest';
import { E2EECryptoError } from '../errors';
import {
  associatedData,
  FrameReceiver,
  FrameSender,
  REPLAY_WINDOW_SIZE,
  ReplayWindow,
  type FrameContext,
  type FrameKind,
} from '../frames';
import { COUNTER_LIMIT, concatBytes } from '../noise';
import { fromHex, toHex, TRANSPORT_VECTOR } from './e2eeVectors';

const KEY = Uint8Array.from({ length: 32 }, (_, index) => index);
const CONTEXT: FrameContext = { method: 'POST', path: '/api/v1/chats/c1' };
const SMALL_WINDOW = 64;

const ad = (kind: FrameKind = 'body', context: FrameContext = CONTEXT) => associatedData(kind, context);
const bytes = (text: string) => new TextEncoder().encode(text);
const counterOf = (frame: Uint8Array) => new DataView(frame.buffer, frame.byteOffset).getUint32(0, true);

function littleEndian64(counter: number): Uint8Array {
  const out = new Uint8Array(8);
  const view = new DataView(out.buffer);
  view.setUint32(0, counter % 0x1_0000_0000, true);
  view.setUint32(4, Math.floor(counter / 0x1_0000_0000), true);
  return out;
}

describe('the frames of the shared vector', () => {
  const keyOf = (direction: string) =>
    fromHex(
      direction === 'initiator_to_responder'
        ? TRANSPORT_VECTOR.key_initiator_to_responder
        : TRANSPORT_VECTOR.key_responder_to_initiator,
    );

  it.each(TRANSPORT_VECTOR.frames.map((frame) => [`${frame.kind} #${frame.counter}`, frame] as const))(
    'open to their plaintext and are sealed byte for byte again: %s',
    (_name, frame) => {
      const context = { method: frame.method, path: frame.path };
      const kind = frame.kind as FrameKind;

      expect(
        new TextDecoder().decode(
          new FrameReceiver(keyOf(frame.direction)).open(fromHex(frame.frame), ad(kind, context)),
        ),
      ).toBe(frame.plaintext);
      // The vector reaches counters a session would need billions of frames to get to, so the sender starts there.
      const sender = new FrameSender(keyOf(frame.direction));
      (sender as unknown as { next: number }).next = frame.counter;
      expect(toHex(sender.seal(bytes(frame.plaintext), ad(kind, context)))).toBe(frame.frame);
    },
  );
});

describe('a sender and a receiver', () => {
  it('number frames consecutively and open them in any order', () => {
    const sender = new FrameSender(KEY);
    const receiver = new FrameReceiver(KEY);
    const frames = [0, 1, 2, 3, 4].map((index) => sender.seal(bytes(`m${index}`), ad()));

    expect(frames.map(counterOf)).toEqual([0, 1, 2, 3, 4]);
    expect(
      [3, 0, 4, 1, 2].map((index) => new TextDecoder().decode(receiver.open(frames[index] as Uint8Array, ad()))),
    ).toEqual(['m3', 'm0', 'm4', 'm1', 'm2']);
  });

  it('open a frame once', () => {
    const frame = new FrameSender(KEY).seal(bytes('x'), ad());
    const receiver = new FrameReceiver(KEY);

    receiver.open(frame, ad());
    expect(() => receiver.open(frame, ad())).toThrow('Frame counter rejected');
  });

  it('refuse a frame that fell out of the window', () => {
    const sender = new FrameSender(KEY);
    const receiver = new FrameReceiver(KEY, SMALL_WINDOW);
    const old = sender.seal(bytes('old'), ad());
    for (let i = 0; i < SMALL_WINDOW; i += 1) {
      sender.seal(bytes('skipped'), ad());
    }

    receiver.open(sender.seal(bytes('new'), ad()), ad());
    expect(() => receiver.open(old, ad())).toThrow('Frame counter rejected');
  });

  it('still open the oldest frame the window covers', () => {
    const sender = new FrameSender(KEY);
    const receiver = new FrameReceiver(KEY, SMALL_WINDOW);
    const oldest = sender.seal(bytes('oldest'), ad());
    for (let i = 0; i < SMALL_WINDOW - 2; i += 1) {
      sender.seal(bytes('skipped'), ad());
    }

    receiver.open(sender.seal(bytes('new'), ad()), ad());
    expect(new TextDecoder().decode(receiver.open(oldest, ad()))).toBe('oldest');
  });

  it('let a slow response survive a busy event stream (the default window is far wider than WireGuard is)', () => {
    const sender = new FrameSender(KEY);
    const receiver = new FrameReceiver(KEY);
    const slow = sender.seal(bytes('slow'), ad());
    for (let i = 0; i < 20_000; i += 1) {
      sender.seal(bytes('event'), ad());
    }
    receiver.open(sender.seal(bytes('newest'), ad()), ad());

    expect(new TextDecoder().decode(receiver.open(slow, ad()))).toBe('slow');
    expect(REPLAY_WINDOW_SIZE).toBeGreaterThan(20_000);
  });

  it('are not moved by a forged frame, even one with a huge counter', () => {
    const sender = new FrameSender(KEY);
    const receiver = new FrameReceiver(KEY);
    const first = sender.seal(bytes('first'), ad());
    const forged = concatBytes(littleEndian64(COUNTER_LIMIT - 1), new Uint8Array(32));

    expect(() => receiver.open(forged, ad())).toThrow('Decryption failed');
    expect(new TextDecoder().decode(receiver.open(first, ad()))).toBe('first');
  });

  it('do not burn a counter on a failed authentication', () => {
    const frame = new FrameSender(KEY).seal(bytes('x'), ad());
    const receiver = new FrameReceiver(KEY);

    expect(() => receiver.open(frame, ad('json'))).toThrow('Decryption failed');
    expect(new TextDecoder().decode(receiver.open(frame, ad()))).toBe('x');
  });

  it('refuse every single flipped byte of a frame', () => {
    const frame = new FrameSender(KEY).seal(bytes('payload'), ad());
    const receiver = new FrameReceiver(KEY);

    for (let index = 0; index < frame.length; index += 1) {
      const tampered = frame.slice();
      tampered[index] = (tampered[index] ?? 0) ^ 1;
      expect(() => receiver.open(tampered, ad())).toThrow(E2EECryptoError);
    }
    expect(new TextDecoder().decode(receiver.open(frame, ad()))).toBe('payload');
  });

  it('refuse a frame too short to hold a tag', () => {
    expect(() => new FrameReceiver(KEY).open(new Uint8Array(23), ad())).toThrow('Frame too short');
  });

  it('refuse a counter that is not an exact integer in a browser', () => {
    const frame = concatBytes(littleEndian64(COUNTER_LIMIT), new Uint8Array(32));

    expect(() => new FrameReceiver(KEY).open(frame, ad())).toThrow('Frame counter rejected');
  });

  it('stop sealing when the counters are used up', () => {
    const sender = new FrameSender(KEY);
    (sender as unknown as { next: number }).next = COUNTER_LIMIT;

    expect(() => sender.seal(bytes('x'), ad())).toThrow('exhausted');
  });

  it('keep the two directions apart', () => {
    const frame = new FrameSender(KEY).seal(bytes('x'), ad());

    expect(() => new FrameReceiver(new Uint8Array(32)).open(frame, ad())).toThrow(E2EECryptoError);
  });
});

describe('what a frame is bound to', () => {
  it.each([
    ['another kind', 'json', CONTEXT],
    ['a pair token kind', 'pair', CONTEXT],
    ['an event kind', 'event', CONTEXT],
    ['another method', 'body', { method: 'PUT', path: '/api/v1/chats/c1' }],
    ['another path', 'body', { method: 'POST', path: '/api/v1/chats/c2' }],
    ['a longer path', 'body', { method: 'POST', path: '/api/v1/chats/c1/' }],
  ] as const)('opens as nothing but what it was sealed for: %s', (_name, kind, context) => {
    const frame = new FrameSender(KEY).seal(bytes('x'), ad());

    expect(() => new FrameReceiver(KEY).open(frame, ad(kind, context))).toThrow('Decryption failed');
  });

  it('compares the method without regard to case', () => {
    const frame = new FrameSender(KEY).seal(bytes('x'), ad('body', { method: 'patch', path: '/p' }));

    expect(
      new TextDecoder().decode(new FrameReceiver(KEY).open(frame, ad('body', { method: 'PATCH', path: '/p' }))),
    ).toBe('x');
  });

  it('writes the path as UTF-8, the way the daemon does', () => {
    const context = { method: 'GET', path: '/api/v1/chats/你好' };
    const frame = new FrameSender(KEY).seal(bytes('x'), ad('body', context));

    expect(new TextDecoder().decode(new FrameReceiver(KEY).open(frame, ad('body', context)))).toBe('x');
  });
});

describe('the replay window against a model', () => {
  /** Linear congruential generator: reproducible without a seeded Math.random. */
  function rng(seed: number): () => number {
    let state = seed;
    return () => {
      state = (state * 1_664_525 + 1_013_904_223) % 0x1_0000_0000;
      return state / 0x1_0000_0000;
    };
  }

  it.each(Array.from({ length: 20 }, (_, seed) => seed))(
    'agrees with the plain definition on random sequences (seed %i)',
    (seed) => {
      const size = 16;
      const next = rng(seed + 1);
      const steps = [-40, -17, -16, -15, -3, -1, 0, 1, 2, 5, 16, 17, 90];
      const window = new ReplayWindow(size);
      const seen = new Set<number>();
      let top = -1;

      for (let i = 0; i < 400; i += 1) {
        const counter = Math.max(0, Math.max(top, 0) + (steps[Math.floor(next() * steps.length)] ?? 0));
        const expected = counter > top || (top - counter < size && !seen.has(counter));

        expect(window.accepts(counter)).toBe(expected);
        if (expected && next() < 0.85) {
          window.commit(counter);
          seen.add(counter);
          top = Math.max(top, counter);
        }
      }
    },
  );

  it('never accepts a counter outside the exactly representable range', () => {
    const window = new ReplayWindow();

    expect(window.accepts(-1)).toBe(false);
    expect(window.accepts(COUNTER_LIMIT)).toBe(false);
    expect(window.accepts(1.5)).toBe(false);
    expect(window.accepts(Number.NaN)).toBe(false);
    expect(window.accepts(COUNTER_LIMIT - 1)).toBe(true);
  });

  it('forgets nothing it should remember when the counter jumps by more than the window', () => {
    const window = new ReplayWindow(SMALL_WINDOW);
    window.commit(3);
    window.commit(3 + SMALL_WINDOW * 5);

    expect(window.accepts(3)).toBe(false);
    expect(window.accepts(3 + SMALL_WINDOW * 5)).toBe(false);
    expect(window.accepts(3 + SMALL_WINDOW * 5 - 1)).toBe(true);
  });
});
