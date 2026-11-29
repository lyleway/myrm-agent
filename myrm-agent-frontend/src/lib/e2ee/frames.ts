import { E2EECryptoError } from './errors';
import { aeadOpen, aeadSeal, concatBytes, COUNTER_LIMIT, TAG_BYTES } from './noise';

/**
 * Transport frames of an E2EE session: one counter-numbered, context-bound AEAD message each, byte for byte what
 * `myrm-agent-server/app/remote_access/e2ee/frames.py` produces. A frame is `LE64(counter) || ChaCha20-Poly1305`.
 * Requests overlap and arrive in any order, so the counter travels with the frame and the receiver keeps a window.
 * The associated data names the frame's kind, the request method and the request path: an intermediary that holds a
 * frame can neither replay it (counter) nor aim it at another endpoint or use it as another kind of message.
 */
export const FRAME_VERSION = 2;
/** Wider than WireGuard's 8192: a slow response must not fall behind the counters a chatty event stream keeps moving. */
export const REPLAY_WINDOW_SIZE = 65536;

const COUNTER_BYTES = 8;
const CONTEXT_TAG = new TextEncoder().encode(`myrm-e2ee/${FRAME_VERSION}`);
const SEPARATOR = Uint8Array.of(0);
const encoder = new TextEncoder();

/** What a frame carries; a frame opens only as the kind it was sealed as. */
export type FrameKind = 'body' | 'pair' | 'json' | 'event';

/** The request a frame belongs to. `path` is the percent-decoded path of the URL, without the query string. */
export type FrameContext = {
  method: string;
  path: string;
};

export function associatedData(kind: FrameKind, { method, path }: FrameContext): Uint8Array {
  return concatBytes(
    CONTEXT_TAG,
    SEPARATOR,
    encoder.encode(kind),
    SEPARATOR,
    encoder.encode(method.toUpperCase()),
    SEPARATOR,
    encoder.encode(path),
  );
}

/** Remembers which of the last `size` counters were seen; ask first (`accepts`), commit only once the frame authenticated. */
export class ReplayWindow {
  private top = -1;
  private readonly seen: Uint8Array;

  constructor(readonly size: number = REPLAY_WINDOW_SIZE) {
    this.seen = new Uint8Array(Math.ceil(size / 8));
  }

  accepts(counter: number): boolean {
    // Safe integers end at 2^53 - 1, so this also holds the receiver to COUNTER_LIMIT, where the sender stops.
    if (!Number.isSafeInteger(counter) || counter < 0) {
      return false;
    }
    if (counter > this.top) {
      return true;
    }
    return this.top - counter < this.size && !this.isSeen(counter);
  }

  commit(counter: number): void {
    if (counter > this.top) {
      // The slots of the counters that are new to the window held counters that just fell out of it.
      const forgotten = Math.min(counter - this.top, this.size);
      for (let step = 1; step <= forgotten; step += 1) {
        this.setSeen(this.top + step, false);
      }
      this.top = counter;
    }
    this.setSeen(counter, true);
  }

  private isSeen(counter: number): boolean {
    const slot = counter % this.size;
    return ((this.seen[slot >> 3] ?? 0) & (1 << (slot & 7))) !== 0;
  }

  private setSeen(counter: number, value: boolean): void {
    const slot = counter % this.size;
    const mask = 1 << (slot & 7);
    this.seen[slot >> 3] = value ? (this.seen[slot >> 3] ?? 0) | mask : (this.seen[slot >> 3] ?? 0) & ~mask;
  }
}

function counterBytes(counter: number): Uint8Array {
  const bytes = new Uint8Array(COUNTER_BYTES);
  const view = new DataView(bytes.buffer);
  view.setUint32(0, counter % 0x1_0000_0000, true);
  view.setUint32(4, Math.floor(counter / 0x1_0000_0000), true);
  return bytes;
}

function counterOf(frame: Uint8Array): number {
  const view = new DataView(frame.buffer, frame.byteOffset, COUNTER_BYTES);
  // Above 2^53 the sum below stops being exact, and a counter that large is refused by the window anyway.
  return view.getUint32(4, true) * 0x1_0000_0000 + view.getUint32(0, true);
}

/** Seals the frames of one direction, each under the next counter. */
export class FrameSender {
  private next = 0;

  constructor(private readonly key: Uint8Array) {}

  seal(plaintext: Uint8Array, ad: Uint8Array): Uint8Array {
    if (this.next >= COUNTER_LIMIT) {
      throw new E2EECryptoError('Session exhausted its counters');
    }
    const counter = this.next;
    this.next += 1;
    return concatBytes(counterBytes(counter), aeadSeal(this.key, counter, ad, plaintext));
  }
}

/** Opens the frames of one direction, once each. */
export class FrameReceiver {
  private readonly window: ReplayWindow;

  constructor(
    private readonly key: Uint8Array,
    windowSize: number = REPLAY_WINDOW_SIZE,
  ) {
    this.window = new ReplayWindow(windowSize);
  }

  open(frame: Uint8Array, ad: Uint8Array): Uint8Array {
    if (frame.length < COUNTER_BYTES + TAG_BYTES) {
      throw new E2EECryptoError('Frame too short');
    }
    const counter = counterOf(frame);
    if (!this.window.accepts(counter)) {
      throw new E2EECryptoError('Frame counter rejected');
    }
    const plaintext = aeadOpen(this.key, counter, ad, frame.subarray(COUNTER_BYTES));
    this.window.commit(counter);
    return plaintext;
  }
}
