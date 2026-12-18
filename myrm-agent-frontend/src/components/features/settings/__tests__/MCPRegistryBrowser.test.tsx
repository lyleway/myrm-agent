/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';

import type { MCPRegistryInstallOption, MCPRegistryServer } from '@/services/mcpRegistry';

const search = vi.hoisted(() => vi.fn());

const stableT = (key: string, values?: Record<string, string | number>) =>
  values ? `${key}:${JSON.stringify(values)}` : key;

vi.mock('next-intl', () => ({ useTranslations: () => stableT }));
vi.mock('@/services/mcpRegistry', () => ({ searchMCPRegistry: search }));

import { MCPRegistryBrowser } from '../mcp/MCPRegistryBrowser';

const option: MCPRegistryInstallOption = {
  transport: 'streamable_http',
  url: 'https://mcp.acme.dev/mcp',
  command: null,
  args: [],
  env: {},
  headers: {},
  inputs: [],
};

const listed = (name: string): MCPRegistryServer => ({
  qualifiedName: `io.acme/${name}`,
  displayName: name,
  description: '',
  version: '1.0.0',
  iconUrl: null,
  homepage: null,
  installOptions: [option],
});

const page = (names: string[], nextCursor: string | null = null) => ({ servers: names.map(listed), nextCursor });

const onSelectInstall = vi.fn();

/** Lets the 300 ms search debounce elapse and the answer settle. */
const settle = () => act(() => vi.advanceTimersByTimeAsync(300));

const open = (installed: string[] = []) =>
  render(<MCPRegistryBrowser installedNames={new Set(installed)} onSelectInstall={onSelectInstall} />);

describe('MCPRegistryBrowser', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    search.mockReset().mockResolvedValue(page([]));
    onSelectInstall.mockReset();
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });

  it('打开就列出第一页；再点「加载更多」按同一个搜索接着取下一页，并且重复的条目只留一份', async () => {
    search.mockResolvedValueOnce(page(['alpha', 'beta'], 'c1')).mockResolvedValueOnce(page(['beta', 'gamma']));
    open();
    await settle();
    expect(search).toHaveBeenLastCalledWith('', null);
    expect(screen.getAllByText(/^(alpha|beta)$/)).toHaveLength(2);

    fireEvent.click(screen.getByText('mcpRegistryLoadMore'));
    await settle();

    expect(search).toHaveBeenLastCalledWith('', 'c1');
    expect(screen.getAllByText(/^(alpha|beta|gamma)$/).map((node) => node.textContent)).toEqual([
      'alpha',
      'beta',
      'gamma',
    ]);
    expect(screen.queryByText('mcpRegistryLoadMore')).toBeNull();
  });

  it('新的搜索词还在防抖时点「加载更多」：接着产生该游标的那次搜索，不把旧游标发给新词', async () => {
    search.mockResolvedValueOnce(page(['alpha'], 'c1')).mockResolvedValueOnce(page(['beta']));
    open();
    await settle();

    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'weather' } });
    fireEvent.click(screen.getByText('mcpRegistryLoadMore'));
    await act(async () => {});

    expect(search).toHaveBeenLastCalledWith('', 'c1');
    expect(screen.getAllByText(/^(alpha|beta)$/)).toHaveLength(2);
  });

  it('输入关键字：停顿后才搜索，换了搜索就从第一页重新开始', async () => {
    search.mockResolvedValueOnce(page(['alpha'], 'c1')).mockResolvedValueOnce(page(['weather-a']));
    open();
    await settle();

    fireEvent.change(screen.getByRole('searchbox'), { target: { value: ' weather ' } });
    expect(search).toHaveBeenCalledTimes(1);
    await settle();

    expect(search).toHaveBeenLastCalledWith('weather', null);
    expect(screen.queryByText('alpha')).toBeNull();
    expect(screen.getByText('weather-a')).toBeTruthy();
  });

  it('输入的字数不够搜索时，说明文字换成最少字数的提示', async () => {
    open();
    await settle();
    expect(screen.getByText('mcpRegistryBrowseNotice')).toBeTruthy();

    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'ab' } });

    expect(screen.getByText(`mcpRegistrySearchMinChars:${JSON.stringify({ count: 3 })}`)).toBeTruthy();
  });

  it('只采用最后一次搜索的结果：先发出的搜索晚到也不会盖掉新的', async () => {
    let finishOld: (result: ReturnType<typeof page>) => void = () => {};
    search
      .mockImplementationOnce(() => new Promise((resolve) => (finishOld = resolve)))
      .mockResolvedValueOnce(page(['fresh']));
    open();
    await settle();
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'fresh' } });
    await settle();

    await act(async () => finishOld(page(['stale'])));

    expect(screen.getByText('fresh')).toBeTruthy();
    expect(screen.queryByText('stale')).toBeNull();
  });

  it('加载失败：提示失败并给出重新加载，重新加载从第一页开始', async () => {
    search.mockResolvedValueOnce(page(['alpha'], 'stale-cursor')).mockRejectedValueOnce(new Error('HTTP 400'));
    search.mockResolvedValueOnce(page(['alpha', 'beta']));
    open();
    await settle();

    fireEvent.click(screen.getByText('mcpRegistryLoadMore'));
    await settle();
    expect(screen.getByText('mcpRegistryLoadFailed')).toBeTruthy();
    expect(screen.getByText('alpha')).toBeTruthy();

    fireEvent.click(screen.getByText('mcpRegistryReload'));
    await settle();

    expect(search).toHaveBeenLastCalledWith('', null);
    expect(screen.queryByText('mcpRegistryLoadFailed')).toBeNull();
    expect(screen.getByText('beta')).toBeTruthy();
  });

  it('第一页就失败时只提示失败，不说「没有结果」', async () => {
    search.mockRejectedValueOnce(new Error('offline'));
    open();
    await settle();

    expect(screen.getByText('mcpRegistryLoadFailed')).toBeTruthy();
    expect(screen.queryByText('mcpRegistryNoResults')).toBeNull();
  });

  it('已装的服务器显示「已安装」，其余点「安装」把整台服务器交给调用方', async () => {
    search.mockResolvedValueOnce(page(['alpha', 'beta']));
    open(['io.acme/alpha']);
    await settle();

    expect(screen.getAllByText('mcpRegistryInstalled')).toHaveLength(1);
    fireEvent.click(screen.getByText('mcpRegistryInstall'));

    expect(onSelectInstall).toHaveBeenCalledWith(listed('beta'));
  });
});
