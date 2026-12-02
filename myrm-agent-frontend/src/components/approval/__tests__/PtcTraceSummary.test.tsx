/** @vitest-environment jsdom */
/**
 * [INPUT]
 * - ../PtcTraceSummary (real, with the real settings store)
 * - locales/{en,zh}.json (real copy, through the real next-intl translator)
 *
 * [OUTPUT]
 * - Test suite proving the script overview reads a script's scale on one line, surfaces a payment there, and lists each
 *   tool with its calls, risks and files only when asked
 *
 * [POS]
 * A person approving a multi-tool script decides on this overview: it must be short when closed, complete when open,
 * say plainly when it is partial, and never show the internal id of a connector.
 */

import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { PtcTrace, PtcTraceTool } from '@/lib/approval/ptcTrace';
import type { MCPServiceConfig } from '@/store/config/types';
import useConfigStore from '@/store/useConfigStore';
import type { MockLocale } from '@/test-utils/realIntl';
import PtcTraceSummary from '../PtcTraceSummary';

const intl = vi.hoisted(() => ({ locale: 'en' as MockLocale }));

vi.mock('next-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => intl.locale));

const connector = (name: string): MCPServiceConfig => ({
  name,
  type: 'streamable_http',
  url: 'https://example.com/mcp',
  description: '',
  enabled: true,
});

const tool = (name: string, extra: Partial<PtcTraceTool> = {}): PtcTraceTool => ({
  tool: name,
  calls: 1,
  spends: false,
  claims: {},
  paths: [],
  ...extra,
});

const traceOf = (tools: PtcTraceTool[], extra: Partial<PtcTrace> = {}): PtcTrace => ({
  tools,
  toolCount: tools.length,
  callCount: tools.reduce((sum, entry) => sum + entry.calls, 0),
  highestRisk: 'none',
  truncated: false,
  ...extra,
});

const SHOP = tool('mcp__shop__create_charge', { spends: true });
const FILES = tool('mcp__files__remove', {
  calls: 2,
  claims: { destructiveHint: true },
  paths: ['/home/me/notes/old.md', '/home/me/notes/older.md'],
});
const WEB = tool('mcp__web__fetch', { claims: { openWorldHint: true } });

const toggle = () => screen.getByRole('button');
const open = () => fireEvent.click(toggle());
const rows = () => screen.getAllByTestId('ptc-trace-tool');

beforeEach(() => {
  intl.locale = 'en';
  act(() => useConfigStore.setState({ mcpConfigs: [], orgMcpConfigs: [] }));
});

afterEach(() => {
  cleanup();
});

describe('PtcTraceSummary closed', () => {
  it('reads the scale of the script on one line and lists nothing until asked', () => {
    render(<PtcTraceSummary trace={traceOf([SHOP, FILES, WEB], { highestRisk: 'spend' })} />);

    expect(toggle()).toHaveTextContent('Calls 3 tools (4 calls)');
    expect(toggle()).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByText('/home/me/notes/old.md')).toBeNull();
    expect(screen.queryByRole('list')).toBeNull();
  });

  it('says one tool and one call in the singular', () => {
    render(<PtcTraceSummary trace={traceOf([tool('mcp__demo__list_items')])} />);

    expect(toggle()).toHaveTextContent('Calls 1 tool (1 call)');
  });

  it('words the same line in Chinese', () => {
    intl.locale = 'zh';
    render(<PtcTraceSummary trace={traceOf([SHOP, FILES, WEB])} />);

    expect(toggle()).toHaveTextContent('调用 3 个工具（共 4 次）');
  });

  it('says a payment on the line itself and marks the card', () => {
    render(<PtcTraceSummary trace={traceOf([SHOP, FILES], { highestRisk: 'spend' })} />);

    expect(within(toggle()).getByText('May spend money')).toBeInTheDocument();
    expect(screen.getByTestId('ptc-trace')).toHaveAttribute('data-risk', 'spend');
  });

  it.each([
    ['destructive', { destructiveHint: true }],
    ['openWorld', { openWorldHint: true }],
  ] as const)("keeps a %s declaration off the line: the declarations are the header's", (risk, claims) => {
    render(<PtcTraceSummary trace={traceOf([tool('mcp__a__b', { claims })], { highestRisk: risk })} />);

    expect(toggle().textContent).not.toMatch(/declared|spend/i);
    expect(screen.getByTestId('ptc-trace')).toHaveAttribute('data-risk', risk);
  });

  it('says the list is partial on the line when the harness could not list everything', () => {
    render(<PtcTraceSummary trace={traceOf([FILES], { truncated: true })} />);

    expect(within(toggle()).getByText('Partial list')).toBeInTheDocument();
  });

  it('does not say partial for a whole listing', () => {
    render(<PtcTraceSummary trace={traceOf([FILES])} />);

    expect(screen.queryByText('Partial list')).toBeNull();
  });
});

describe('PtcTraceSummary open', () => {
  it('lists each tool in the order it was given, with its calls', () => {
    render(<PtcTraceSummary trace={traceOf([SHOP, FILES, WEB], { highestRisk: 'spend' })} />);

    open();

    expect(toggle()).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByRole('list', { name: 'What this script calls' })).toContainElement(rows()[0]);
    expect(rows().map((row) => row.textContent)).toEqual([
      expect.stringContaining('create charge · shop'),
      expect.stringContaining('remove · files'),
      expect.stringContaining('fetch · web'),
    ]);
    expect(within(rows()[0]).getByText('1 call')).toBeInTheDocument();
    expect(within(rows()[1]).getByText('2 calls')).toBeInTheDocument();
  });

  it('closes again on a second click', () => {
    render(<PtcTraceSummary trace={traceOf([FILES])} />);

    open();
    open();

    expect(toggle()).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByText('/home/me/notes/old.md')).toBeNull();
  });

  it('names a connector the way its owner named it', () => {
    act(() => useConfigStore.setState({ mcpConfigs: [connector('天气')] }));
    render(<PtcTraceSummary trace={traceOf([tool('mcp__unnamed_dd4acd__get_forecast')])} />);

    open();

    expect(rows()[0]).toHaveTextContent('get forecast · 天气');
  });

  it('never shows the internal id of a connector nobody named', () => {
    const { container } = render(<PtcTraceSummary trace={traceOf([tool('mcp__unnamed_dd4acd__get_forecast')])} />);

    open();

    expect(rows()[0]).toHaveTextContent('get forecast · a connected service');
    expect(container.textContent).not.toContain('unnamed');
  });

  it('shows an import no skill answers to as the script wrote it', () => {
    render(<PtcTraceSummary trace={traceOf([tool('mcp_ghost_skill.haunt')])} />);

    open();

    expect(screen.getByText('mcp_ghost_skill.haunt')).toBeInTheDocument();
  });

  it('says a tool that was imported and never called directly was not called directly', () => {
    render(<PtcTraceSummary trace={traceOf([tool('mcp__demo__list_items', { calls: 0 })])} />);

    open();

    expect(screen.getByText('Not called directly')).toBeInTheDocument();
    expect(screen.queryByText('0 calls')).toBeNull();
  });

  it('badges each tool with what is known about it: a payment, and what its provider declares', () => {
    render(<PtcTraceSummary trace={traceOf([SHOP, FILES, WEB], { highestRisk: 'spend' })} />);

    open();

    expect(within(rows()[0]).getByText('May spend money')).toBeInTheDocument();
    expect(within(rows()[1]).getByText('Declared destructive')).toBeInTheDocument();
    expect(within(rows()[2]).getByText('Declared external access')).toBeInTheDocument();
    expect(within(rows()[1]).queryByText('May spend money')).toBeNull();
  });

  it('lists the files a tool names under that tool, as the script typed them', () => {
    render(<PtcTraceSummary trace={traceOf([SHOP, FILES])} />);

    open();

    const files = screen.getByRole('list', { name: 'Files named in the script' });
    expect(
      within(files)
        .getAllByRole('listitem')
        .map((item) => item.textContent),
    ).toEqual(['/home/me/notes/old.md', '/home/me/notes/older.md']);
    expect(screen.getAllByRole('list', { name: 'Files named in the script' })).toHaveLength(1);
  });

  it('words the open overview in Chinese', () => {
    intl.locale = 'zh';
    render(<PtcTraceSummary trace={traceOf([SHOP, FILES], { highestRisk: 'spend' })} />);

    open();

    expect(screen.getByRole('list', { name: '这段脚本会调用什么' })).toBeInTheDocument();
    expect(screen.getByText('2 次调用')).toBeInTheDocument();
    expect(screen.getAllByText('可能涉及付款')).toHaveLength(2);
    expect(screen.getByRole('list', { name: '脚本里点名的文件' })).toBeInTheDocument();
  });

  it('counts the tools it could not list and asks the person to read the script', () => {
    render(<PtcTraceSummary trace={traceOf([SHOP, FILES], { toolCount: 5, callCount: 64, truncated: true })} />);

    expect(toggle()).toHaveTextContent('Calls 5 tools (64 calls)');
    open();

    expect(screen.getByText('3 more tools are not listed')).toBeInTheDocument();
    expect(screen.getByText(/Read the script itself before approving/)).toBeInTheDocument();
  });

  it('says one unlisted tool in the singular', () => {
    render(<PtcTraceSummary trace={traceOf([SHOP], { toolCount: 2, truncated: true })} />);

    open();

    expect(screen.getByText('1 more tool is not listed')).toBeInTheDocument();
  });

  it('shows no partial notes for a whole listing', () => {
    render(<PtcTraceSummary trace={traceOf([SHOP, FILES])} />);

    open();

    expect(screen.queryByText(/not listed/)).toBeNull();
    expect(screen.queryByText(/Read the script itself/)).toBeNull();
  });
});
