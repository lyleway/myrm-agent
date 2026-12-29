import { afterEach, describe, it, expect, vi } from 'vitest';
import {
  formatDuration,
  formatLocalTimestamp,
  getCurrentTimestamp,
  formatMessageTimestamp,
  parseServerTimestamp,
  toDatetimeLocalValue,
} from '../timeUtils';

describe('timeUtils', () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  describe('parseServerTimestamp', () => {
    it('reads an offset-less timestamp as UTC, with or without fractional seconds', () => {
      expect(parseServerTimestamp('2026-10-15T10:30:00').toISOString()).toBe('2026-10-15T10:30:00.000Z');
      expect(parseServerTimestamp('2026-10-15T10:30:00.172919').getTime()).toBe(Date.UTC(2026, 9, 15, 10, 30, 0, 172));
      expect(parseServerTimestamp('2026-10-15 10:30:00').toISOString()).toBe('2026-10-15T10:30:00.000Z');
    });

    it('leaves a timestamp that names its offset alone', () => {
      expect(parseServerTimestamp('2026-10-15T10:30:00Z').toISOString()).toBe('2026-10-15T10:30:00.000Z');
      expect(parseServerTimestamp('2026-10-15T18:30:00+08:00').toISOString()).toBe('2026-10-15T10:30:00.000Z');
    });

    it('stays invalid for text that is not a timestamp', () => {
      expect(Number.isNaN(parseServerTimestamp('not-a-date').getTime())).toBe(true);
    });
  });

  describe('toDatetimeLocalValue', () => {
    // One instant in three zones: text built from the UTC digits, or from a fixed offset, is wrong in all but one.
    it.each([
      ['Asia/Shanghai', '2031-01-15T10:30'],
      ['America/New_York', '2031-01-14T21:30'],
      ['UTC', '2031-01-15T02:30'],
    ] as const)('shows 2031-01-15 02:30:45 UTC as the clock of %s, to the minute', (timeZone, text) => {
      vi.stubEnv('TZ', timeZone);

      expect(toDatetimeLocalValue(new Date('2031-01-15T02:30:45Z'))).toBe(text);
    });

    it('zero-pads every field', () => {
      vi.stubEnv('TZ', 'UTC');

      expect(toDatetimeLocalValue(new Date('2031-03-04T05:06:00Z'))).toBe('2031-03-04T05:06');
    });

    it('is read back as the same instant by the input, which parses its text in the same zone', () => {
      vi.stubEnv('TZ', 'Asia/Shanghai');
      const instant = new Date('2031-01-15T02:30:00Z');

      expect(new Date(toDatetimeLocalValue(instant)).getTime()).toBe(instant.getTime());
    });

    it('is empty for a time that is not valid, so the input shows nothing', () => {
      expect(toDatetimeLocalValue(new Date('not-a-date'))).toBe('');
    });
  });

  describe('formatLocalTimestamp', () => {
    it('formats minutes and seconds on the viewer clock', () => {
      vi.stubEnv('TZ', 'Asia/Shanghai');

      expect(formatLocalTimestamp(new Date('2031-03-04T05:06:07Z'))).toBe('2031-03-04 13:06');
      expect(formatLocalTimestamp(new Date('2031-03-04T05:06:07Z'), { seconds: true })).toBe(
        '2031-03-04 13:06:07',
      );
    });

    it('returns an empty string for an invalid date', () => {
      expect(formatLocalTimestamp(new Date('not-a-date'))).toBe('');
    });
  });

  describe('formatDuration', () => {
    it('reads an offset-less start against an offset-bearing end on one clock', () => {
      expect(formatDuration('2026-08-12T00:00:00', '2026-08-12T00:00:42Z')).toBe('42s');
    });

    it('formats seconds only', () => {
      const start = '2026-08-12T00:00:00.000Z';
      expect(formatDuration(start, '2026-08-12T00:00:42.000Z')).toBe('42s');
    });

    it('formats minutes with seconds', () => {
      const start = '2026-08-12T00:00:00.000Z';
      expect(formatDuration(start, '2026-08-12T00:08:30.000Z')).toBe('8m 30s');
    });

    it('formats whole minutes', () => {
      const start = '2026-08-12T00:00:00.000Z';
      expect(formatDuration(start, '2026-08-12T00:10:00.000Z')).toBe('10m');
    });

    it('formats hours with minutes', () => {
      const start = '2026-08-12T00:00:00.000Z';
      expect(formatDuration(start, '2026-08-12T01:05:00.000Z')).toBe('1h 5m');
    });

    it('formats whole hours', () => {
      const start = '2026-08-12T00:00:00.000Z';
      expect(formatDuration(start, '2026-08-12T01:00:00.000Z')).toBe('1h');
    });

    it('returns placeholder when a timestamp is missing', () => {
      expect(formatDuration(null, '2026-08-12T00:00:42.000Z')).toBe('—');
      expect(formatDuration('2026-08-12T00:00:00.000Z', null)).toBe('—');
      expect(formatDuration(undefined, undefined)).toBe('—');
    });

    it('returns placeholder when timestamps are invalid', () => {
      expect(formatDuration('not-a-date', '2026-08-12T00:00:42.000Z')).toBe('—');
    });

    it('returns placeholder when end precedes start', () => {
      const start = '2026-08-12T00:00:42.000Z';
      const end = '2026-08-12T00:00:00.000Z';
      expect(formatDuration(start, end)).toBe('—');
    });

    it('formats zero seconds', () => {
      const start = '2026-08-12T00:00:00.000Z';
      expect(formatDuration(start, start)).toBe('0s');
    });
  });

  describe('getCurrentTimestamp', () => {
    it('should return current timestamp in seconds', () => {
      const before = Date.now() / 1000;
      const result = getCurrentTimestamp();
      const after = Date.now() / 1000;

      expect(result).toBeGreaterThanOrEqual(before);
      expect(result).toBeLessThanOrEqual(after);
    });

    it('should return a number', () => {
      expect(typeof getCurrentTimestamp()).toBe('number');
    });
  });

  describe('formatMessageTimestamp', () => {
    it('should show HH:mm for today', () => {
      const now = new Date();
      now.setHours(14, 30, 0, 0);
      const result = formatMessageTimestamp(now, 'en', 'Yesterday');
      expect(result.label).toBe('14:30');
      expect(result.title).toBeTruthy();
    });

    it('should show yesterday label + HH:mm for yesterday', () => {
      const yesterday = new Date();
      yesterday.setDate(yesterday.getDate() - 1);
      yesterday.setHours(9, 15, 0, 0);
      const result = formatMessageTimestamp(yesterday, 'en', 'Yesterday');
      expect(result.label).toBe('Yesterday 09:15');
    });

    it('should show zh yesterday label', () => {
      const yesterday = new Date();
      yesterday.setDate(yesterday.getDate() - 1);
      yesterday.setHours(20, 0, 0, 0);
      const result = formatMessageTimestamp(yesterday, 'zh', '昨天');
      expect(result.label).toBe('昨天 20:00');
    });

    it('should show month+day for same year (en)', () => {
      const currentYear = new Date().getFullYear();
      const date = new Date(currentYear, 2, 15, 10, 45);
      const result = formatMessageTimestamp(date, 'en', 'Yesterday');
      expect(result.label).toMatch(/Mar 15, 10:45/);
    });

    it('should show M月d日 for same year (zh)', () => {
      const currentYear = new Date().getFullYear();
      const date = new Date(currentYear, 2, 15, 10, 45);
      const result = formatMessageTimestamp(date, 'zh', '昨天');
      expect(result.label).toBe('3月15日 10:45');
    });

    it('should show full date with year for different year (en)', () => {
      const date = new Date(2023, 11, 25, 18, 30);
      const result = formatMessageTimestamp(date, 'en', 'Yesterday');
      expect(result.label).toMatch(/Dec 25, 2023, 18:30/);
    });

    it('should show full date with year for different year (zh)', () => {
      const date = new Date(2023, 11, 25, 18, 30);
      const result = formatMessageTimestamp(date, 'zh', '昨天');
      expect(result.label).toBe('2023年12月25日 18:30');
    });

    it('should return empty strings for invalid date', () => {
      const result = formatMessageTimestamp('invalid-date', 'en', 'Yesterday');
      expect(result.label).toBe('');
      expect(result.title).toBe('');
    });

    it('should return empty strings for NaN timestamp', () => {
      const result = formatMessageTimestamp(NaN, 'en', 'Yesterday');
      expect(result.label).toBe('');
      expect(result.title).toBe('');
    });

    it('should accept number timestamp', () => {
      const now = Date.now();
      const result = formatMessageTimestamp(now, 'en', 'Yesterday');
      expect(result.label).toBeTruthy();
      expect(result.title).toBeTruthy();
    });

    it('should accept ISO string input', () => {
      const today = new Date();
      today.setHours(8, 0, 0, 0);
      const result = formatMessageTimestamp(today.toISOString(), 'en', 'Yesterday');
      expect(result.label).toBeTruthy();
    });

    it('should degrade gracefully for unknown locale without throwing', () => {
      const date = new Date(2023, 5, 10, 12, 0);
      // Intl 对未登记语言标签按运行时默认 locale 优雅降级，年份与 24 小时制时间恒存在
      const result = formatMessageTimestamp(date, 'xx', 'Hier');
      expect(result.label).toContain('2023');
      expect(result.label).toContain('12:00');
    });

    it('should generate hover title with full date info', () => {
      const now = new Date();
      now.setHours(14, 30, 0, 0);
      const result = formatMessageTimestamp(now, 'en', 'Yesterday');
      expect(result.title).toContain('30');
      expect(result.title.length).toBeGreaterThan(10);
    });

    it('should render full-precision hover titles per native locale hour cycle', () => {
      const date = new Date(2023, 11, 25, 18, 30, 45);
      expect(formatMessageTimestamp(date, 'en', 'Yesterday').title).toBe('Monday, December 25, 2023 at 06:30:45 PM');
      expect(formatMessageTimestamp(date, 'zh', '昨天').title).toBe('2023年12月25日星期一 18:30:45');
    });

    it('should work with zh locale for same year', () => {
      const currentYear = new Date().getFullYear();
      const date = new Date(currentYear, 0, 5, 9, 0);
      const result = formatMessageTimestamp(date, 'zh', '昨天');
      expect(result.label).toBeTruthy();
      expect(result.title).toBeTruthy();
    });
  });
});
