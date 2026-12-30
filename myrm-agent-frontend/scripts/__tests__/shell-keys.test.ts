// @vitest-environment node
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import {
  collectChatReachableFiles,
  collectChatUsedLocaleKeys,
  collectLocaleLeafPaths,
} from '../shell-keys.mjs';

const frontendRoot = process.cwd();
const messages = JSON.parse(readFileSync(path.join(frontendRoot, 'locales/zh.json'), 'utf-8')) as Record<
  string,
  unknown
>;
const leaves = collectLocaleLeafPaths(messages);

describe('chat shell key extraction', () => {
  it('walks the entry and chat routes without pulling non-chat route pages', () => {
    const files = collectChatReachableFiles(frontendRoot);
    const relative = [...files].map((file) => path.relative(frontendRoot, file).replaceAll('\\', '/'));
    expect(relative).toContain('src/components/features/chat-window/ChatWindow.tsx');
    expect(relative).toContain('src/components/features/memory/pending/PendingMemoryDialog.tsx');
    expect(relative).not.toContain('src/app/settings/[tab]/page.tsx');
    expect(relative).not.toContain('src/app/eval-lab/page.tsx');
    expect(relative.every((file) => !file.includes('__tests__'))).toBe(true);
  });

  it('keeps literal, template-prefix, forwarded-translator and unbound-helper keys', () => {
    const used = collectChatUsedLocaleKeys(frontendRoot, leaves);
    for (const key of [
      'growthDashboard.title',
      'kanban.chatTaskCreatedTitle',
      'evalLab.saveFromChatTitle',
      'memory.conflict.chatBannerTitle',
      'memory.types.profile',
      'subagentDashboard.sortSpawn',
      'settings.wiki.title',
      'settings.skills.history.rollback',
    ]) {
      expect(used.has(key), key).toBe(true);
    }
    expect(used.size).toBeGreaterThan(1000);
    expect(used.size).toBeLessThan(leaves.size);
  });

  it('collects nested locale paths and distinguishes leaf strings', () => {
    const paths = collectLocaleLeafPaths({ a: { b: 'x', c: { d: 'y' } }, empty: {} });
    expect([...paths].sort()).toEqual(['a.b', 'a.c.d', 'empty']);
  });
});
