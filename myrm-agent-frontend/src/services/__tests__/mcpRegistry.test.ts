import { beforeEach, describe, expect, it, vi } from 'vitest';

const apiRequest = vi.hoisted(() => vi.fn());
vi.mock('@/lib/api', () => ({ apiRequest }));

import { searchMCPRegistry } from '../mcpRegistry';

describe('searchMCPRegistry', () => {
  beforeEach(() => {
    apiRequest.mockReset();
    apiRequest.mockResolvedValue({ servers: [], nextCursor: null });
  });

  it('browses without any query string and stays silent so the caller shows the failure', async () => {
    await searchMCPRegistry();

    expect(apiRequest).toHaveBeenCalledWith('/integrations/mcp/registry/search', { method: 'GET', silent: true });
  });

  it('sends the search text and the cursor of the next page, encoded', async () => {
    await searchMCPRegistry('git hub&co', 'io.github.acme/git:1.0.0');

    const url = new URL(apiRequest.mock.calls[0][0] as string, 'http://localhost');
    expect(url.pathname).toBe('/integrations/mcp/registry/search');
    expect(Object.fromEntries(url.searchParams)).toEqual({
      q: 'git hub&co',
      cursor: 'io.github.acme/git:1.0.0',
    });
  });

  it('leaves out a parameter that is empty', async () => {
    await searchMCPRegistry('', 'next-page');

    expect(apiRequest.mock.calls[0][0]).toBe('/integrations/mcp/registry/search?cursor=next-page');
  });
});
