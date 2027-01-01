import { describe, expect, it } from 'vitest';

import { randomHex } from '../randomHex';

describe('randomHex', () => {
  it('encodes every byte as two lowercase hex digits, keeping the leading zero of small bytes', () => {
    const fixedBytes = {
      getRandomValues: (array: Uint8Array) => {
        array.set([0x00, 0x0a, 0xff]);
        return array;
      },
    };

    expect(randomHex(3, fixedBytes)).toBe('000aff');
  });

  it('draws the requested number of bytes from Web Crypto', () => {
    expect(randomHex(8)).toMatch(/^[0-9a-f]{16}$/);
    expect(randomHex(6)).toMatch(/^[0-9a-f]{12}$/);
  });

  it('gives different values on each call', () => {
    expect(randomHex(16)).not.toBe(randomHex(16));
  });
});
