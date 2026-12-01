/** @vitest-environment jsdom */
/**
 * [INPUT]
 * - ../McpAppViewer (real; the backend fetch is replaced)
 *
 * [OUTPUT]
 * - Test suite proving the viewer asks for a view's UI resource under the credential owner the view names
 *
 * [POS]
 * One MCP server can have a session per agent, each presenting its own agent's credentials. The view carries the owner
 * of the session that made it, and the backend reads the resource through that session only.
 */

import { render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { McpAppView } from '@/store/chat/types';
import { McpAppViewer } from '../McpAppViewer';

const { fetchWithTimeout } = vi.hoisted(() => ({ fetchWithTimeout: vi.fn() }));

vi.mock('@/lib/api', () => ({ fetchWithTimeout }));

const VIEW: McpAppView = { resourceUri: 'ui://linear/board', serverName: 'linear' };

/** The query the backend was asked with on its nth resource read. */
function queryOfRead(nth: number): URLSearchParams {
  const [path] = fetchWithTimeout.mock.calls[nth] as [string];
  return new URL(path, 'http://localhost').searchParams;
}

beforeEach(() => {
  fetchWithTimeout.mockResolvedValue({
    ok: true,
    json: async () => ({ data: { content: btoa('<p>app</p>') } }),
  });
});

afterEach(() => {
  fetchWithTimeout.mockReset();
});

describe('McpAppViewer resource read', () => {
  it('names the credential owner of the view', async () => {
    render(<McpAppViewer view={{ ...VIEW, credentialOwner: 'agent-1' }} />);
    await screen.findByTitle('title');

    expect(Object.fromEntries(queryOfRead(0))).toEqual({
      uri: 'ui://linear/board',
      server: 'linear',
      credential_owner: 'agent-1',
    });
  });

  it('names no owner for a view of credentials shared between agents', async () => {
    render(<McpAppViewer view={VIEW} />);
    await screen.findByTitle('title');

    expect(Object.fromEntries(queryOfRead(0))).toEqual({ uri: 'ui://linear/board', server: 'linear' });
  });

  it('reads the resource again under the owner of a view that replaces it', async () => {
    const { rerender } = render(<McpAppViewer view={{ ...VIEW, credentialOwner: 'agent-1' }} />);
    await screen.findByTitle('title');

    rerender(<McpAppViewer view={{ ...VIEW, credentialOwner: 'agent-2' }} />);

    await vi.waitFor(() => expect(fetchWithTimeout).toHaveBeenCalledTimes(2));
    expect(queryOfRead(1).get('credential_owner')).toBe('agent-2');
  });
});
