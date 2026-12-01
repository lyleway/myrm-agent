import { describe, expect, it } from 'vitest';
import {
  isUrl,
  isValidExternalUrl,
  isValidPublicIngressBaseUrl,
  normalizePublicIngressBaseUrl,
} from '../urlUtils';

describe('isUrl', () => {
  it('accepts http and https URLs', () => {
    expect(isUrl('https://example.com/a?b=1')).toBe(true);
    expect(isUrl('http://localhost:3000')).toBe(true);
  });

  it.each([
    "javascript:alert('https://example.com')",
    'data:text/html,https://example.com',
    'file:///tmp/a.txt?from=https://example.com',
  ])('rejects the non-web scheme in %s even though it mentions a web URL', (text) => {
    expect(isUrl(text)).toBe(false);
  });

  it.each(['see https://example.com', 'www.example.com', 'plain words', ''])(
    'rejects %j, which is not a URL on its own',
    (text) => {
      expect(isUrl(text)).toBe(false);
    },
  );
});

describe('isValidExternalUrl', () => {
  it('should accept standard http and https URLs', () => {
    expect(isValidExternalUrl('https://example.com')).toBe(true);
    expect(isValidExternalUrl('http://localhost:3000')).toBe(true);
    expect(isValidExternalUrl('https://docs.example.com/wiki?page=1#heading')).toBe(true);
  });

  it('should reject dangerous javascript: and data: URLs', () => {
    expect(isValidExternalUrl('javascript:alert(1)')).toBe(false);
    expect(isValidExternalUrl('javascript://example.com?http://evil.com')).toBe(false);
    expect(isValidExternalUrl('data:text/html;base64,PHNjcmlwdD4=')).toBe(false);
  });

  it('should reject file: and custom desktop schemes to prevent escape', () => {
    expect(isValidExternalUrl('file:///etc/passwd')).toBe(false);
    expect(isValidExternalUrl('custom-protocol://action')).toBe(false);
    expect(isValidExternalUrl('tauri://ipc')).toBe(false);
  });

  it('should reject empty or malformed inputs', () => {
    expect(isValidExternalUrl('')).toBe(false);
    expect(isValidExternalUrl('   ')).toBe(false);
    expect(isValidExternalUrl('not a url')).toBe(false);
  });
});

describe('publicIngressUrl', () => {
  it('normalize trims and strips trailing slashes', () => {
    expect(normalizePublicIngressBaseUrl('  https://a.example.com/  ')).toBe(
      'https://a.example.com'
    );
    expect(normalizePublicIngressBaseUrl('')).toBe('');
  });

  it('validate accepts empty or https only', () => {
    expect(isValidPublicIngressBaseUrl('')).toBe(true);
    expect(isValidPublicIngressBaseUrl('https://a.example.com')).toBe(true);
    expect(isValidPublicIngressBaseUrl('http://a.example.com')).toBe(false);
    expect(isValidPublicIngressBaseUrl('not-a-url')).toBe(false);
  });
});
