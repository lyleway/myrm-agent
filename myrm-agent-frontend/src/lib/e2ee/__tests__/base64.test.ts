import { describe, expect, it } from 'vitest';
import { decodeUrlBase64, encodeUrlBase64 } from '../base64';
import { E2EECryptoError } from '../errors';

const standard = (bytes: Uint8Array) => btoa(String.fromCharCode(...bytes));

describe('encodeUrlBase64', () => {
  it('uses the URL-safe alphabet and no padding', () => {
    const bytes = new Uint8Array([255, 254, 253, 0, 1, 2, 251]);

    expect(encodeUrlBase64(bytes)).toBe('__79AAEC-w');
    expect(encodeUrlBase64(bytes)).not.toMatch(/[+/=]/);
  });

  it('encodes nothing as nothing', () => {
    expect(encodeUrlBase64(new Uint8Array(0))).toBe('');
  });

  it('copes with input far longer than one slice of arguments', () => {
    const bytes = Uint8Array.from({ length: 200_001 }, (_, index) => index % 251);

    expect(decodeUrlBase64(encodeUrlBase64(bytes))).toEqual(bytes);
  });
});

describe('decodeUrlBase64', () => {
  it.each(Array.from({ length: 12 }, (_, length) => length))(
    'round-trips %i bytes, whatever padding they would need',
    (length) => {
      const bytes = Uint8Array.from({ length }, (_, index) => 250 - index * 7);

      expect(decodeUrlBase64(encodeUrlBase64(bytes))).toEqual(bytes);
    },
  );

  it('accepts the standard alphabet with padding as well', () => {
    const bytes = new Uint8Array([10, 20, 30, 255, 254]);

    expect(decodeUrlBase64(standard(bytes))).toEqual(bytes);
  });

  it('accepts the URL-safe alphabet with or without padding', () => {
    expect(decodeUrlBase64('__79AAEC-w')).toEqual(new Uint8Array([255, 254, 253, 0, 1, 2, 251]));
    expect(decodeUrlBase64('__79AAEC-w==')).toEqual(new Uint8Array([255, 254, 253, 0, 1, 2, 251]));
  });

  it.each(['***', 'a', 'ab$d', '日本'])('refuses %j as not base64', (value) => {
    expect(() => decodeUrlBase64(value)).toThrow(E2EECryptoError);
  });
});
