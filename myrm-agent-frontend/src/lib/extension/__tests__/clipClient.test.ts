/**
 * @vitest-environment node
 *
 * The extension's clip client against a stubbed server: how a job the server rejected, failed or saved comes back to
 * the background script.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { pollClipJob, submitClipToWiki } from '../../../../../myrm-agent-extension/src/wiki/clip_client.js';

const CLIP_CONFIG = {
  serverUrl: 'ws://127.0.0.1:8081/api/v1/ws/extension',
  authToken: 'token',
  clipAgentId: 'agent-1',
};
const CAPTURED_PAGE = {
  ok: true,
  payload: {
    source_url: 'https://example.com/portal',
    title: 'Portal',
    clip_mode: 'full_page',
    html: '<html><body>portal</body></html>',
    markdown: '',
    folder_path: '',
    queue_compile: false,
    assets: [],
  },
};

const jsonResponse = (body: unknown) => ({ ok: true, json: async () => body });

/** The upload is accepted as `job-1`; the first status poll answers with `job`. */
function serveJob(job: Record<string, unknown>) {
  const fetchMock = vi
    .fn()
    .mockResolvedValueOnce(jsonResponse({ job_id: 'job-1' }))
    .mockResolvedValueOnce(jsonResponse({ job_id: 'job-1', ...job }));
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

beforeEach(() => {
  vi.stubGlobal('chrome', {
    i18n: { getMessage: (key: string) => `__${key}__` },
    scripting: { executeScript: vi.fn().mockResolvedValue([]) },
    tabs: { sendMessage: vi.fn().mockResolvedValue(CAPTURED_PAGE) },
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('submitClipToWiki with a rejected clip', () => {
  it.each([
    ['empty_body', '__errClipEmptyBody__'],
    ['navigation_only', '__errClipNavigationOnly__'],
  ])('shows the localized copy for %s and reports no success', async (reason, copy) => {
    serveJob({ state: 'failed', rejected_reason: reason, error_message: 'Clip rejected: server sentence' });

    const result = await submitClipToWiki({ id: 7 }, 'full_page', CLIP_CONFIG);

    expect(result).toEqual({ ok: false, rejected_reason: reason, error: copy });
  });

  it('keeps the server sentence for a reason a newer server sends', async () => {
    serveJob({ state: 'failed', rejected_reason: 'a_reason_from_a_newer_server', error_message: 'Clip rejected: new' });

    const result = await submitClipToWiki({ id: 7 }, 'full_page', CLIP_CONFIG);

    expect(result).toEqual({
      ok: false,
      rejected_reason: 'a_reason_from_a_newer_server',
      error: 'Clip rejected: new',
    });
  });
});

describe('submitClipToWiki with a server that sends no rejected_reason', () => {
  it('reports a failed job with its own sentence, as before the field existed', async () => {
    serveJob({ state: 'failed', error_message: 'Compiler is down' });

    const result = await submitClipToWiki({ id: 7 }, 'full_page', CLIP_CONFIG);

    expect(result).toEqual({ ok: false, error: 'Compiler is down' });
  });

  it('falls back to the generic failure copy when the failed job has no sentence', async () => {
    serveJob({ state: 'failed', rejected_reason: null, error_message: '' });

    const result = await submitClipToWiki({ id: 7 }, 'full_page', CLIP_CONFIG);

    expect(result).toEqual({ ok: false, error: '__errClipFailed__' });
  });

  it('reports a saved clip with its path', async () => {
    serveJob({ state: 'succeeded', written: true, rejected_reason: null, relative_path: 'clips/2026-12/web_a.md' });

    const result = await submitClipToWiki({ id: 7 }, 'full_page', CLIP_CONFIG);

    expect(result).toEqual({ ok: true, relative_path: 'clips/2026-12/web_a.md' });
  });

  it('keeps the duplicate and security outcomes typed', async () => {
    serveJob({ state: 'succeeded', conflict: true, rejected_reason: null });
    expect(await submitClipToWiki({ id: 7 }, 'full_page', CLIP_CONFIG)).toEqual({
      ok: false,
      conflict: true,
      error: '__errAlreadyClipped__',
    });

    serveJob({ state: 'succeeded', security_blocked: true, rejected_reason: null });
    expect(await submitClipToWiki({ id: 7 }, 'full_page', CLIP_CONFIG)).toEqual({
      ok: false,
      security_blocked: true,
      error: '__errSecurityBlocked__',
    });
  });
});

describe('pollClipJob', () => {
  const BASE_URL = 'http://127.0.0.1:8081';

  it('returns a failed job that carries a rejected_reason as data', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse({ state: 'failed', rejected_reason: 'empty_body', error_message: 'x' }));
    vi.stubGlobal('fetch', fetchMock);

    await expect(pollClipJob(BASE_URL, 'token', 'job-1')).resolves.toMatchObject({ rejected_reason: 'empty_body' });
    expect(fetchMock).toHaveBeenCalledWith('http://127.0.0.1:8081/api/v1/wiki/clip/job-1', {
      headers: { Authorization: 'Bearer token' },
    });
  });

  it('throws the server sentence for a failed job without a rejected_reason', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(jsonResponse({ state: 'failed', error_message: 'boom' })));

    await expect(pollClipJob(BASE_URL, 'token', 'job-1')).rejects.toThrow('boom');
  });
});
