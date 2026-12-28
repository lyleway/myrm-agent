import { describe, expect, it } from 'vitest';

import { parseBilingualText, pickBilingualText } from '@/lib/approval/bilingualText';

describe('parseBilingualText', () => {
  it('reads a text that carries both languages and drops the extra keys', () => {
    expect(parseBilingualText({ en: 'Run it', zh: '运行', extra: 1 })).toEqual({ en: 'Run it', zh: '运行' });
  });

  it.each([null, 'Run it', ['Run it'], { en: 'Run it' }, { en: 'Run it', zh: 3 }])('reads no text from %j', (value) => {
    expect(parseBilingualText(value)).toBeUndefined();
  });
});

describe('pickBilingualText', () => {
  it('picks Chinese for every Chinese locale and English for the rest', () => {
    const text = { en: 'Run it', zh: '运行' };

    expect(pickBilingualText(text, 'zh-CN')).toBe('运行');
    expect(pickBilingualText(text, 'zh')).toBe('运行');
    expect(pickBilingualText(text, 'en')).toBe('Run it');
    expect(pickBilingualText(text, 'ja')).toBe('Run it');
  });
});
