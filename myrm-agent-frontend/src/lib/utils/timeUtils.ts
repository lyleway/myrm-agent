/**
 * [POS]
 * Wall-clock time helpers: server timestamps read as UTC, the text a
 * `datetime-local` input holds for an instant, compact run durations
 * (mirroring the backend `_format_duration`), IANA timezone, unix seconds,
 * and locale-aware message timestamp labels via Intl.DateTimeFormat (both
 * app locales natively; hourCycle h23 for the 24-hour clock).
 *
 * [OUTPUT]
 * - parseServerTimestamp
 * - toDatetimeLocalValue
 * - formatLocalTimestamp
 * - formatDuration
 * - getCurrentTimestamp
 * - formatMessageTimestamp
 */

type TimestampVariant = 'time' | 'monthday' | 'fulldate' | 'title';

// Message lists render a label per message; reuse immutable formatters
// instead of reallocating per row (same pattern as relativeTime.ts).
// Row labels keep the 24-hour clock; the hover title follows each locale's
// native hour convention (en 12h / zh 24h), matching full-precision wording.
const VARIANT_OPTIONS: Record<TimestampVariant, Intl.DateTimeFormatOptions> = {
  time: { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' },
  monthday: { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' },
  fulldate: { year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' },
  title: {
    weekday: 'long',
    year: 'numeric',
    month: 'long',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  },
};

const tsFormatterCache = new Map<string, Intl.DateTimeFormat>();

function getTsFormatter(variant: TimestampVariant, locale: string): Intl.DateTimeFormat {
  const key = `${variant}|${locale}`;
  let formatter = tsFormatterCache.get(key);
  if (formatter === undefined) {
    formatter = new Intl.DateTimeFormat(locale, VARIANT_OPTIONS[variant]);
    tsFormatterCache.set(key, formatter);
  }
  return formatter;
}

function isSameCalendarDay(a: Date, b: Date): boolean {
  return a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();
}

const NAIVE_ISO_TIMESTAMP = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/;

/**
 * Parse a timestamp from the server. The server stores naive UTC and some endpoints serialize it without an offset,
 * which `new Date` would read as local time (hours off for anyone east or west of Greenwich); such a value is UTC.
 */
export function parseServerTimestamp(value: string): Date {
  return new Date(NAIVE_ISO_TIMESTAMP.test(value) ? `${value.replace(' ', 'T')}Z` : value);
}

/**
 * The text a `datetime-local` input holds for an instant: its date and clock time to the minute, in the viewer's own
 * zone. The input parses its text in that zone again (`new Date(text)`), so what is shown and saved unchanged is the
 * same instant; `toISOString().slice(0, 16)` would show the UTC clock instead. Empty for an invalid date.
 */
export function toDatetimeLocalValue(moment: Date): string {
  if (Number.isNaN(moment.getTime())) {
    return '';
  }
  const pad = (n: number, width = 2): string => String(n).padStart(width, '0');
  const date = `${pad(moment.getFullYear(), 4)}-${pad(moment.getMonth() + 1)}-${pad(moment.getDate())}`;
  return `${date}T${pad(moment.getHours())}:${pad(moment.getMinutes())}`;
}

/** Format a timestamp on the viewer's wall clock as `yyyy-MM-dd HH:mm` (or with seconds); empty for an invalid date. */
export function formatLocalTimestamp(moment: Date, options: { seconds?: boolean } = {}): string {
  if (Number.isNaN(moment.getTime())) {
    return '';
  }
  const pad = (n: number, width = 2): string => String(n).padStart(width, '0');
  const date = `${pad(moment.getFullYear(), 4)}-${pad(moment.getMonth() + 1)}-${pad(moment.getDate())}`;
  const time = `${pad(moment.getHours())}:${pad(moment.getMinutes())}${options.seconds ? `:${pad(moment.getSeconds())}` : ''}`;
  return `${date} ${time}`;
}

/**
 * Format a wall-clock duration compactly: 42s / 8m 30s / 1h 5m.
 *
 * Mirrors the backend `_format_duration` so notification and detail-page
 * wording stay consistent across surfaces. Returns "—" when the two ISO
 * timestamps are missing or invalid.
 */
export function formatDuration(startIso: string | null | undefined, endIso: string | null | undefined): string {
  if (!startIso || !endIso) {
    return '—';
  }
  const start = parseServerTimestamp(startIso).getTime();
  const end = parseServerTimestamp(endIso).getTime();
  if (Number.isNaN(start) || Number.isNaN(end) || end < start) {
    return '—';
  }
  const totalSeconds = Math.max(0, Math.floor((end - start) / 1000));
  if (totalSeconds < 60) {
    return `${totalSeconds}s`;
  }
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  if (minutes < 60) {
    return seconds === 0 ? `${minutes}m` : `${minutes}m ${seconds}s`;
  }
  const hours = Math.floor(minutes / 60);
  const remMinutes = minutes % 60;
  return remMinutes === 0 ? `${hours}h` : `${hours}h ${remMinutes}m`;
}

/**
 * Get the current timestamp in seconds (Unix timestamp as float).
 *
 * @returns Current timestamp in seconds (float).
 */
export const getCurrentTimestamp = (): number => {
  return Date.now() / 1000;
};

/**
 * 格式化消息时间戳为智能显示格式。
 *
 * @returns {{ label: string; title: string }} label 为简短显示，title 为 hover 完整时间。
 */
export const formatMessageTimestamp = (
  date: Date | string | number,
  locale: string,
  yesterdayLabel: string,
): { label: string; title: string } => {
  const d = date instanceof Date ? date : new Date(date);
  if (!Number.isFinite(d.getTime())) {
    return { label: '', title: '' };
  }

  const now = new Date();
  const yesterday = new Date(now);
  yesterday.setDate(now.getDate() - 1);

  let label: string;
  if (isSameCalendarDay(d, now)) {
    label = getTsFormatter('time', locale).format(d);
  } else if (isSameCalendarDay(d, yesterday)) {
    label = `${yesterdayLabel} ${getTsFormatter('time', locale).format(d)}`;
  } else if (d.getFullYear() === now.getFullYear()) {
    label = getTsFormatter('monthday', locale).format(d);
  } else {
    label = getTsFormatter('fulldate', locale).format(d);
  }

  const title = getTsFormatter('title', locale).format(d);

  return { label, title };
};
