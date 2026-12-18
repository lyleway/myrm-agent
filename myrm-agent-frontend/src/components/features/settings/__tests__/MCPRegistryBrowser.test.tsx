import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

import type { MCPRegistryServer } from '@/services/mcpRegistry';

const apiRequest = vi.hoisted(() => vi.fn());
vi.mock('@/lib/api', () => ({ apiRequest }));

const stableT = (key: string, values?: Record<string, string | number>) =>
  values ? `${key}:${JSON.stringify(values)}` : key;
vi.mock('next-intl', () => ({ useTranslations: () => stableT }));

import { MCPRegistryBrowser } from '../mcp/MCPRegistryBrowser';

const server = (name: string, overrides: Partial<MCPRegistryServer> = {}): MCPRegistryServer => ({
  qualifiedName: `acme/${name}`,
  displayName: name,
  description: `${name} tools`,
  iconUrl: null,
  homepage: null,
  installable: true,
  ...overrides,
});

/** The query parameters of every registry search request made so far. */
const searches = () =>
  apiRequest.mock.calls.map(([url]) => Object.fromEntries(new URL(url as string, 'http://localhost').searchParams));

const renderBrowser = (installed: string[] = [], onSelectInstall = vi.fn()) => {
  render(<MCPRegistryBrowser installedNames={new Set(installed)} onSelectInstall={onSelectInstall} />);
  return onSelectInstall;
};

describe('MCPRegistryBrowser', () => {
  beforeEach(() => {
    apiRequest.mockReset();
    apiRequest.mockResolvedValue({ servers: [], nextCursor: null });
  });

  it('browses on open and hides servers that are already installed', async () => {
    apiRequest.mockResolvedValue({ servers: [server('git'), server('slack')], nextCursor: null });

    renderBrowser(['acme/slack']);

    expect(await screen.findByText('git')).toBeInTheDocument();
    expect(screen.queryByText('slack')).not.toBeInTheDocument();
    expect(searches()).toEqual([{ limit: '20' }]);
  });

  it('searches once the text reaches the registry minimum and sends it trimmed', async () => {
    renderBrowser();
    await waitFor(() => expect(searches()).toHaveLength(1));

    fireEvent.change(screen.getByRole('searchbox'), { target: { value: '  github  ' } });

    await waitFor(() => expect(searches()).toHaveLength(2));
    expect(searches()[1]).toEqual({ limit: '20', q: 'github' });
    expect(await screen.findByText('mcpRegistryNoResultsFor:{"query":"github"}')).toBeInTheDocument();
  });

  it('does not search text shorter than the minimum and says why', async () => {
    renderBrowser();
    await waitFor(() => expect(searches()).toHaveLength(1));

    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'gi' } });

    expect(screen.getByText('mcpRegistrySearchMinChars:{"min":3}')).toBeInTheDocument();
    await new Promise((resolve) => setTimeout(resolve, 500));
    expect(searches()).toHaveLength(1);
  });

  it('loads the next page with the cursor and stops offering more on the last page', async () => {
    apiRequest.mockResolvedValueOnce({ servers: [server('git')], nextCursor: 'cursor-1' });
    apiRequest.mockResolvedValueOnce({ servers: [server('slack')], nextCursor: null });

    renderBrowser();
    fireEvent.click(await screen.findByText('mcpRegistryLoadMore'));

    expect(await screen.findByText('slack')).toBeInTheDocument();
    expect(screen.getByText('git')).toBeInTheDocument();
    expect(searches()[1]).toEqual({ limit: '20', cursor: 'cursor-1' });
    expect(screen.queryByText('mcpRegistryLoadMore')).not.toBeInTheDocument();
  });

  it('continues the list on screen when "load more" is clicked while a new search is still debouncing', async () => {
    apiRequest.mockResolvedValueOnce({ servers: [server('git')], nextCursor: 'cursor-1' });
    renderBrowser();
    const loadMore = await screen.findByText('mcpRegistryLoadMore');

    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'github' } });
    fireEvent.click(loadMore);

    await waitFor(() => expect(searches()).toHaveLength(2));
    // The cursor belongs to the browse listing: it must not be paired with the text typed since.
    expect(searches()[1]).toEqual({ limit: '20', cursor: 'cursor-1' });
  });

  it('offers install for runnable servers and only a link for the rest', async () => {
    apiRequest.mockResolvedValue({
      servers: [
        server('git'),
        server('imageonly', { installable: false, homepage: 'https://acme.dev/imageonly' }),
        server('nolink', { installable: false }),
      ],
      nextCursor: null,
    });

    const onSelectInstall = renderBrowser();
    await screen.findByText('imageonly');

    expect(screen.getAllByText('mcpRegistryInstall')).toHaveLength(1);
    expect(screen.getAllByText('mcpRegistryUnsupported')).toHaveLength(2);
    const link = screen.getByRole('link', { name: 'mcpRegistryOpenPage' });
    expect(link).toHaveAttribute('href', 'https://acme.dev/imageonly');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
    expect(link).toHaveAttribute('target', '_blank');

    fireEvent.click(screen.getByText('mcpRegistryInstall'));
    expect(onSelectInstall).toHaveBeenCalledWith('acme/git');
  });

  it('shows a publisher icon without a referrer and falls back to the placeholder when it fails to load', async () => {
    apiRequest.mockResolvedValue({
      servers: [server('git', { iconUrl: 'https://cdn.acme.dev/git.png' })],
      nextCursor: null,
    });

    const { container } = render(<MCPRegistryBrowser installedNames={new Set()} onSelectInstall={vi.fn()} />);
    await screen.findByText('git');

    const icon = container.querySelector('img') as HTMLImageElement;
    expect(icon).toHaveAttribute('src', 'https://cdn.acme.dev/git.png');
    expect(icon).toHaveAttribute('referrerpolicy', 'no-referrer');

    fireEvent.error(icon);

    expect(container.querySelector('img')).toBeNull();
    expect(screen.getByText('git')).toBeInTheDocument();
  });

  it('shows the failure instead of an empty list', async () => {
    apiRequest.mockRejectedValue(new Error('registry unreachable'));

    renderBrowser();

    expect(await screen.findByText('registry unreachable')).toBeInTheDocument();
    expect(screen.queryByText('mcpRegistryNoResults')).not.toBeInTheDocument();
  });
});
