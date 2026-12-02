import { afterEach, describe, expect, it, vi } from 'vitest';
import { createUuid, type UuidCrypto } from '@/lib/utils/uuid';

const V4_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

/** A crypto whose random bytes are all `value`, so the layout of the built id can be asserted exactly. */
function bytesOf(value: number): UuidCrypto {
  return {
    getRandomValues: <T extends ArrayBufferView | null>(array: T): T => {
      if (array) {
        new Uint8Array(array.buffer, array.byteOffset, array.byteLength).fill(value);
      }
      return array;
    },
  };
}

describe('createUuid', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('uses the native randomUUID where the browser offers it, called on the crypto object itself', () => {
    const source: UuidCrypto = {
      ...bytesOf(0),
      randomUUID() {
        // A detached call throws "Illegal invocation" in browsers; the method must be invoked on its owner.
        return this === source ? 'native-id' : 'detached-call';
      },
    };

    expect(createUuid(source)).toBe('native-id');
  });

  it('builds a version 4 id from random bytes where randomUUID is missing', () => {
    expect(createUuid(bytesOf(0x00))).toBe('00000000-0000-4000-8000-000000000000');
    expect(createUuid(bytesOf(0xff))).toBe('ffffffff-ffff-4fff-bfff-ffffffffffff');
  });

  it('yields ids shaped like native ones that do not repeat', () => {
    const source: UuidCrypto = { getRandomValues: globalThis.crypto.getRandomValues.bind(globalThis.crypto) };
    const ids = Array.from({ length: 200 }, () => createUuid(source));

    expect(ids.every((id) => V4_ID.test(id))).toBe(true);
    expect(new Set(ids).size).toBe(ids.length);
  });

  it('reads the global crypto when no source is given', () => {
    expect(createUuid()).toMatch(V4_ID);
  });

  it('works on a global crypto without randomUUID, which is what a plain-http origin has', () => {
    vi.stubGlobal('crypto', { getRandomValues: globalThis.crypto.getRandomValues.bind(globalThis.crypto) });

    expect(createUuid()).toMatch(V4_ID);
  });

  it('fails loudly instead of handing out a guessable id when there is no Web Crypto', () => {
    expect(() => createUuid({} as UuidCrypto)).toThrow('Web Crypto');

    vi.stubGlobal('crypto', undefined);

    expect(() => createUuid()).toThrow('Web Crypto');
  });
});
