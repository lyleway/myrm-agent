import { afterEach, describe, expect, it, vi } from 'vitest';

import type { Message } from '@/store/chat/types';
import { parseMessages } from '@/store/chat/messageHydration';

// The server gives a message's time with an offset; `parseMessages` hands it to `Date.parse`, which reads the offset and
// ignores the browser's zone. A time without an offset would be read as the browser's local time instead.
const INSTANT_MS = Date.UTC(2026, 11, 1, 4, 53, 41, 90);

const SPELLINGS = [
  ['a Z suffix', '2026-12-01T04:53:41.090404Z'],
  ['a +00:00 suffix', '2026-12-01T04:53:41.090404+00:00'],
  ['a +08:00 suffix', '2026-12-01T12:53:41.090404+08:00'],
] as const;

// The local clock hour at that instant in each zone.
const ZONES = [
  ['Asia/Shanghai', 12],
  ['America/Los_Angeles', 20],
  ['UTC', 4],
] as const;

function persistedRow(createdAt: string): Message {
  return {
    messageId: 'msg-1',
    chatId: 'chat-1',
    role: 'user',
    content: 'hello',
    createdAt,
    metadata: {},
  } as unknown as Message;
}

describe('parseMessages message time', () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  describe.each(ZONES)('in %s', (zone, localHour) => {
    it.each(SPELLINGS)('reads a createdAt with %s as the instant it names', (_label, createdAt) => {
      vi.stubEnv('TZ', zone);

      const [parsed] = parseMessages([persistedRow(createdAt)]);

      expect(parsed.createdAt.getTime()).toBe(INSTANT_MS);
      expect(parsed.createdAt.getHours()).toBe(localHour);
    });
  });
});
