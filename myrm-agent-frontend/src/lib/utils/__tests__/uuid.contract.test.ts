/**
 * [INPUT] Every non-test .ts / .tsx source under src.
 * [OUTPUT] Vitest: ids come from createUuid; no source asks the browser for crypto.randomUUID itself.
 * [POS] Guard against a new call site reintroducing the crash of every page on a plain-http origin: browsers expose
 * randomUUID only in secure contexts (https, localhost), so a phone that opens the desktop's LAN address has none,
 * and the same code that works on the developer's localhost throws there. Nothing but a plain-http page shows it.
 */
import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

const SRC_ROOT = join(process.cwd(), 'src');
const UUID_MODULE = join('lib', 'utils', 'uuid.ts');
/** `crypto.randomUUID`, `window.crypto.randomUUID`, `globalThis.crypto?.randomUUID?.()` and the like. */
const DIRECT_CALL = /\bcrypto\??\.randomUUID\b/;
const KNOWN_CALL_SITES = [
  join('hooks', 'globalEvents', 'useGlobalEvents.ts'),
  join('services', 'config', 'adapters', 'BaseAdapter.ts'),
  join('lib', 'approval', 'resumeDrawerApprovalStream.ts'),
  join('components', 'features', 'theme-studio', 'studio-profile.ts'),
  join('lib', 'remote-profiles.ts'),
  join('hooks', 'voice', 'useLiveMeetingNotes.ts'),
];

const sources = readdirSync(SRC_ROOT, { recursive: true, encoding: 'utf8' })
  .filter((file) => /\.tsx?$/.test(file) && !file.includes('__tests__') && !file.includes('.test.'))
  .filter((file) => file !== UUID_MODULE)
  .map((file) => ({ file, path: join('src', file), text: readFileSync(join(SRC_ROOT, file), 'utf8') }));

const isComment = (line: string): boolean => /^\s*(\/\/|\/\*|\*)/.test(line);

describe('uuid contract', () => {
  it.each(KNOWN_CALL_SITES)('%s gets its ids from createUuid', (file) => {
    const source = sources.find((candidate) => candidate.file === file);

    expect(source, `${file} is no longer found, so the scan cannot be trusted`).toBeDefined();
    expect(source?.text).toMatch(/\bcreateUuid\b/);
  });

  it('keeps crypto.randomUUID behind createUuid', () => {
    const offenders = sources
      .filter(({ text }) => text.split('\n').some((line) => !isComment(line) && DIRECT_CALL.test(line)))
      .map(({ path }) => path);

    expect(offenders).toEqual([]);
  });
});
