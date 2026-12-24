import { describe, expect, it } from 'vitest';

import type { ProgressItem } from '@/store/chat/types';
import { collectActiveFiles, formatBytes } from '../activeFiles';

type FileItem = {
  file_path: string;
  line_range?: string;
  action_type?: string;
  size_bytes?: string;
  diff?: string;
  diff_truncated?: boolean;
};

const step = (items: FileItem[], toolName?: string): ProgressItem => ({
  step_key: 'file_editor',
  tool_name: toolName,
  items,
});

const ADDED_ONLY = ['--- a/x', '+++ b/x', '@@ -0,0 +1 @@', '+new line'].join('\n');
const REPLACED = ['--- a/x', '+++ b/x', '@@ -1 +1 @@', '-old line', '+new line'].join('\n');

describe('collectActiveFiles: action', () => {
  it.each<[string | undefined, string]>([
    [undefined, 'read'],
    ['view_file', 'read'],
    ['write_file', 'write'],
    ['str_replace', 'write'],
    ['list_files', 'search'],
    ['glob', 'search'],
  ])('derives the action from tool %s when the backend sent none', (toolName, expected) => {
    const [file] = collectActiveFiles([step([{ file_path: 'a.py' }], toolName)], null);

    expect(file.action).toBe(expected);
  });

  it('trusts the backend action_type over the tool name', () => {
    const [file] = collectActiveFiles([step([{ file_path: 'a.py', action_type: 'reading' }], 'write_file')], null);

    expect(file.action).toBe('reading');
  });
});

describe('collectActiveFiles: input shape', () => {
  it('skips steps without a file list and items without a file_path', () => {
    const steps: ProgressItem[] = [
      { step_key: 'thinking' },
      { step_key: 'answer', items: 'plain text' },
      { step_key: 'search', items: [{ query: 'q' }] },
      { step_key: 'notes', items: [{ text: 'hello' }] },
    ];

    expect(collectActiveFiles(steps, null)).toEqual([]);
  });

  it('parses size_bytes into a number and leaves a missing one undefined', () => {
    const files = collectActiveFiles([step([{ file_path: 'a.py', size_bytes: '2048' }, { file_path: 'b.py' }])], null);

    expect(files.map((file) => file.sizeBytes)).toEqual([2048, undefined]);
  });

  it('names the file and its extension, defaulting to txt without a suffix', () => {
    const files = collectActiveFiles([step([{ file_path: 'src/app/main.tsx' }, { file_path: 'Makefile' }])], null);

    expect(files.map((file) => [file.filename, file.extension])).toEqual([
      ['main.tsx', 'tsx'],
      ['Makefile', 'txt'],
    ]);
  });

  it('keeps different files apart in the order they were touched', () => {
    const files = collectActiveFiles([step([{ file_path: 'b.ts' }, { file_path: 'a.ts' }])], null);

    expect(files.map((file) => file.filename)).toEqual(['b.ts', 'a.ts']);
  });
});

describe('collectActiveFiles: relative path', () => {
  it('strips the workspace prefix and leaves outside paths untouched', () => {
    const files = collectActiveFiles([step([{ file_path: '/ws/src/a.ts' }, { file_path: '/other/b.ts' }])], '/ws');

    expect(files.map((file) => file.relativePath)).toEqual(['src/a.ts', '/other/b.ts']);
  });

  it('shows the path as given when no workspace is known', () => {
    const [file] = collectActiveFiles([step([{ file_path: '/ws/src/a.ts' }])], null);

    expect(file.relativePath).toBe('/ws/src/a.ts');
  });
});

describe('collectActiveFiles: repeated touches of one path', () => {
  it('lets a later write replace the earlier read of the same path', () => {
    const [file] = collectActiveFiles(
      [
        step([{ file_path: 'a.py', line_range: '1-3' }], 'view_file'),
        step([{ file_path: 'a.py', line_range: '5-9' }], 'write_file'),
      ],
      null,
    );

    expect(file).toMatchObject({ action: 'write', lineRange: '5-9' });
  });

  it('keeps the diff of an earlier write that a repeated write does not carry again', () => {
    const files = collectActiveFiles(
      [
        step([{ file_path: 'a.py', action_type: 'write', diff: REPLACED, diff_truncated: true }]),
        step([{ file_path: 'a.py', action_type: 'write', line_range: '4-8' }]),
      ],
      null,
    );

    expect(files).toHaveLength(1);
    expect(files[0]).toMatchObject({ action: 'write', lineRange: '4-8', diff: REPLACED, diff_truncated: true });
  });

  it('replaces the diff and resets the truncation flag when the write brings a new one', () => {
    const [file] = collectActiveFiles(
      [
        step([{ file_path: 'a.py', action_type: 'write', diff: ADDED_ONLY, diff_truncated: true }]),
        step([{ file_path: 'a.py', action_type: 'write', diff: REPLACED }]),
      ],
      null,
    );

    expect(file).toMatchObject({ diff: REPLACED, diff_truncated: false });
  });

  it('refreshes only the line range on a re-read and adopts a diff that arrives with it', () => {
    const [file] = collectActiveFiles(
      [
        step([{ file_path: 'a.py', line_range: '1-10', size_bytes: '100' }], 'view_file'),
        step([{ file_path: 'a.py', line_range: '20-30', diff: REPLACED, diff_truncated: true }], 'view_file'),
      ],
      null,
    );

    expect(file).toMatchObject({
      action: 'read',
      lineRange: '20-30',
      sizeBytes: 100,
      diff: REPLACED,
      diff_truncated: true,
    });
  });
});

describe('collectActiveFiles: one file name under several paths', () => {
  it('merges a relative and an absolute path into one chip that keeps the richer diff', () => {
    const files = collectActiveFiles(
      [
        step([{ file_path: 'src/a.ts', diff: ADDED_ONLY }], 'write_file'),
        step([{ file_path: '/ws/src/a.ts', diff: REPLACED, diff_truncated: true }], 'write_file'),
      ],
      '/ws',
    );

    expect(files).toHaveLength(1);
    expect(files[0]).toMatchObject({
      path: '/ws/src/a.ts',
      relativePath: 'src/a.ts',
      filename: 'a.ts',
      extension: 'ts',
      diff: REPLACED,
      diff_truncated: true,
    });
  });

  it('keeps the write action, the known line range and the known size of either side', () => {
    const [file] = collectActiveFiles(
      [
        step([{ file_path: 'src/a.ts', action_type: 'reading', line_range: '1-5', size_bytes: '10' }]),
        step([{ file_path: '/ws/src/a.ts', action_type: 'write', diff: REPLACED }]),
      ],
      '/ws',
    );

    expect(file).toMatchObject({ action: 'write', lineRange: '1-5', sizeBytes: 10 });
  });

  it.each<[string, string[]]>([
    ['without a diff first', ['src/a.ts', '/ws/src/a.ts']],
    ['without a diff last', ['/ws/src/a.ts', 'src/a.ts']],
  ])('lets the side that has a diff win when the other has none (%s)', (_label, paths) => {
    const withDiff = '/ws/src/a.ts';
    const items = paths.map((file_path) => ({ file_path, ...(file_path === withDiff ? { diff: REPLACED } : {}) }));

    const [file] = collectActiveFiles([step(items)], '/ws');

    expect(file).toMatchObject({ path: withDiff, diff: REPLACED });
  });

  it('keeps the path seen first when both sides carry the same diff', () => {
    const [file] = collectActiveFiles(
      [
        step([
          { file_path: 'src/a.ts', diff: REPLACED },
          { file_path: '/ws/src/a.ts', diff: REPLACED },
        ]),
      ],
      '/ws',
    );

    expect(file.path).toBe('src/a.ts');
  });
});

describe('formatBytes', () => {
  it.each<[number | undefined, string]>([
    [undefined, ''],
    [0, '0 B'],
    [1, '1 B'],
    [1023, '1023 B'],
    [1024, '1 KB'],
    [1536, '1.5 KB'],
    [1024 * 1024, '1 MB'],
    [5 * 1024 ** 3, '5 GB'],
  ])('writes %s as %j', (bytes, expected) => {
    expect(formatBytes(bytes)).toBe(expected);
  });
});
