import { beforeEach, describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({ apiRequest: vi.fn() }));

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  apiRequest: api.apiRequest,
}));

import { ApiError } from '@/lib/api';
import { createFileSnapshot, FILE_SNAPSHOT_REFUSALS, fileSnapshotRefusal } from '../checkpoint';

const refusedWith = (businessCode: string | undefined, status = 422) =>
  new ApiError('server wording', status, [], undefined, businessCode);

describe('createFileSnapshot', () => {
  beforeEach(() => {
    api.apiRequest.mockReset();
  });

  it('posts the workspace and the description and reads the answer as camelCase', async () => {
    api.apiRequest.mockResolvedValue({ success: true, snapshot_id: 'snap-1', working_dir: '/ws' });

    const response = await createFileSnapshot('/ws', 'Before refactor');

    expect(response).toEqual({ success: true, snapshotId: 'snap-1', workingDir: '/ws' });
    const [endpoint, options] = api.apiRequest.mock.calls[0];
    expect(endpoint).toBe('/checkpoint/file-snapshot/create');
    expect(options.method).toBe('POST');
    expect(JSON.parse(options.body)).toEqual({ working_dir: '/ws', description: 'Before refactor' });
  });

  it('keeps the global handler from toasting the server wording: the caller words every failure itself', async () => {
    api.apiRequest.mockResolvedValue({ success: true, snapshot_id: 'snap-1', working_dir: '/ws' });

    await createFileSnapshot('/ws');

    expect(api.apiRequest.mock.calls[0][1].silent).toBe(true);
  });
});

describe('fileSnapshotRefusal', () => {
  it.each(FILE_SNAPSHOT_REFUSALS)('reads %s from a 422 answer', (code) => {
    expect(fileSnapshotRefusal(refusedWith(code))).toBe(code);
  });

  it('knows the three codes the server answers', () => {
    expect([...FILE_SNAPSHOT_REFUSALS]).toEqual([
      'workspace_missing',
      'workspace_root_or_home',
      'workspace_too_many_files',
    ]);
  });

  it.each([
    ['a 500 that carries a refusal code', refusedWith('workspace_missing', 500)],
    ['a 422 with another code', refusedWith('invalid_frontmatter')],
    ['a 422 without a code, the shape of a request validation error', refusedWith(undefined)],
    ['an error that is no ApiError', new Error('network')],
    ['something that is no error', 'workspace_missing'],
  ])('reads nothing from %s', (_case, error) => {
    expect(fileSnapshotRefusal(error)).toBeNull();
  });
});
