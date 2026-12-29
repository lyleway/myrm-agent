import { beforeEach, describe, expect, it } from 'vitest';

import { getLocale, setLocale } from '../index';

describe('getLocale', () => {
  beforeEach(() => {
    document.cookie = 'NEXT_LOCALE=; path=/; max-age=0';
  });

  it('returns a supported locale from the cookie', () => {
    document.cookie = 'NEXT_LOCALE=en; path=/';
    expect(getLocale()).toBe('en');
  });

  it.each(['zh-CN', 'ja', 'ko', 'de', 'zh-TW'])('falls back to the default locale for the unsupported value %s', (value) => {
    document.cookie = `NEXT_LOCALE=${value}; path=/`;
    expect(getLocale()).toBe('zh');
  });

  it('falls back to the default locale without a cookie', () => {
    expect(getLocale()).toBe('zh');
  });

  it('writes the selected locale back to the cookie', () => {
    setLocale('en');
    expect(getLocale()).toBe('en');
  });
});
