import { beforeEach, describe, expect, it, vi } from 'vitest';

const apiRequest = vi.hoisted(() => vi.fn());
vi.mock('@/lib/api', () => ({ apiRequest }));

import { getMCPRegistryDetail, searchMCPRegistry } from '../mcpRegistry';

describe('mcpRegistry service', () => {
  beforeEach(() => {
    apiRequest.mockReset();
    apiRequest.mockResolvedValue({ servers: [], nextCursor: null });
  });

  it('browses with just a page size', async () => {
    await searchMCPRegistry();

    expect(apiRequest).toHaveBeenCalledWith('/integrations/mcp/registry/search?limit=20', {
      method: 'GET',
      silent: true,
    });
  });

  it('sends the search text and the cursor of the next page, encoded', async () => {
    await searchMCPRegistry('git hub&co', 'io.github.acme/git:1.0.0', 5);

    const url = new URL(apiRequest.mock.calls[0][0] as string, 'http://localhost');
    expect(url.pathname).toBe('/integrations/mcp/registry/search');
    expect(Object.fromEntries(url.searchParams)).toEqual({
      limit: '5',
      q: 'git hub&co',
      cursor: 'io.github.acme/git:1.0.0',
    });
  });

  it('asks for the detail of a namespaced server with each path segment encoded', async () => {
    await getMCPRegistryDetail('io.github.acme/git tools');

    expect(apiRequest).toHaveBeenCalledWith('/integrations/mcp/registry/detail/io.github.acme/git%20tools', {
      method: 'GET',
      silent: true,
    });
  });
});
