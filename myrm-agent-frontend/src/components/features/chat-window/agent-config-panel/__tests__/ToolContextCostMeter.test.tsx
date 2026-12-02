/**
 * @vitest-environment jsdom
 *
 * The context cost meter of the agent edit dialog.
 *
 * Real scenario: while the user switches built-in tools and skills on, the meter shows what the draft adds to every
 * turn: a total, the share of each tool, the skill catalog and how many MCP servers are not priced yet. It states
 * measured tokens and never an accuracy verdict. The numbers come from the server; these tests cover how they read.
 */

import { readdirSync, readFileSync } from 'node:fs';
import path from 'node:path';
import React from 'react';
import { describe, it, expect, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';

import {
  ToolContextCostMeter,
  type ToolContextCostMeterProps,
  type Turn1CatalogPreview,
} from '../ToolContextCostMeter';

interface ContextCostMessages {
  agent: {
    configEditor: {
      contextCost: Record<string, string | undefined>;
    };
    configPanel: {
      contextCost: Record<string, string | undefined>;
    };
  };
}

let currentLocale: 'en' | 'zh' = 'en';
vi.mock('next-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => currentLocale));

const preview = (overrides: Partial<Turn1CatalogPreview> = {}): Turn1CatalogPreview => ({
  inline_count: 10,
  hidden_count: 120,
  overflow_count: 0,
  catalog_tokens: 2780,
  search_mounted: true,
  ...overrides,
});

const renderMeter = (overrides: Partial<ToolContextCostMeterProps> = {}) =>
  render(
    <ToolContextCostMeter
      isEvaluating={false}
      toolCosts={[]}
      mcpServerCount={0}
      staleCoreSkillCount={0}
      onSmartPrune={vi.fn()}
      {...overrides}
    />,
  );

/** The widths of the share bar's segments, left to right. */
const segmentWidths = (container: HTMLElement): string[] =>
  Array.from(container.querySelectorAll<HTMLElement>('[aria-hidden="true"] > div')).map(
    (segment) => segment.style.width,
  );

describe('ToolContextCostMeter: what the draft costs per turn', () => {
  it('totals the tools and lists each one, heaviest first, in the language of the interface', () => {
    currentLocale = 'en';
    renderMeter({
      toolCosts: [
        { id: 'browser', tokens: 3879 },
        { id: 'web_search', tokens: 1361 },
      ],
    });

    expect(screen.getByText('~5,240 tokens')).toBeDefined();
    const rows = screen.getAllByRole('listitem').map((row) => row.textContent);
    expect(rows).toEqual(['Browser~3,879 tokens', 'Web Search~1,361 tokens']);
  });

  it('draws one segment per row, sized by its share of the total', () => {
    currentLocale = 'en';
    const { container } = renderMeter({
      toolCosts: [
        { id: 'memory', tokens: 3000 },
        { id: 'tts', tokens: 1000 },
      ],
    });

    expect(segmentWidths(container)).toEqual(['75%', '25%']);
  });

  it('counts the skill catalog in the total and lists it among the tools by size', () => {
    currentLocale = 'en';
    renderMeter({
      toolCosts: [{ id: 'tts', tokens: 249 }],
      catalogPreview: preview({ catalog_tokens: 2780 }),
    });

    expect(screen.getByText('~3,029 tokens')).toBeDefined();
    const rows = screen.getAllByRole('listitem').map((row) => row.textContent);
    expect(rows).toEqual(['Skill catalog~2,780 tokens', 'Text to Speech~249 tokens']);
  });

  it('lists no skill catalog when the skills take no room', () => {
    currentLocale = 'en';
    renderMeter({ toolCosts: [{ id: 'tts', tokens: 249 }], catalogPreview: preview({ catalog_tokens: 0 }) });

    expect(screen.queryByText('Skill catalog')).toBeNull();
    expect(screen.getByText('~249 tokens', { selector: 'span.font-semibold' })).toBeDefined();
  });

  it('reads zero, with no rows, when nothing the server can measure is switched on', () => {
    currentLocale = 'en';
    const { container } = renderMeter();

    expect(screen.getByText('~0 tokens')).toBeDefined();
    expect(screen.queryAllByRole('listitem')).toHaveLength(0);
    expect(segmentWidths(container)).toEqual([]);
  });

  it('shows the Chinese copy with the same numbers', () => {
    currentLocale = 'zh';
    renderMeter({ toolCosts: [{ id: 'browser', tokens: 3879 }] });

    expect(screen.getByText('约 3,879 token', { selector: 'span.font-semibold' })).toBeDefined();
    expect(screen.getByText('浏览器')).toBeDefined();
  });
});

describe('ToolContextCostMeter: servers that are not priced yet', () => {
  it.each([
    [1, 'en', '1 MCP server: its tools are counted once it connects'],
    [3, 'en', '3 MCP servers: their tools are counted once they connect'],
    [2, 'zh', '2 个 MCP 服务：连接后才会计入其工具占用'],
  ] as const)('says so for %i servers in %s', (count, locale, sentence) => {
    currentLocale = locale;
    renderMeter({ mcpServerCount: count });

    expect(screen.getByText(sentence)).toBeDefined();
  });

  it('says nothing without MCP servers', () => {
    currentLocale = 'en';
    renderMeter({ mcpServerCount: 0 });

    expect(screen.queryByText(/MCP server/)).toBeNull();
  });

  it('always names what is not counted, once the measure is in', () => {
    currentLocale = 'en';
    renderMeter();

    expect(screen.getByText('Not counted: the always-on basics (files, shell, web fetch).')).toBeDefined();
  });
});

describe('ToolContextCostMeter: while the server is measuring', () => {
  it('shows no total, rows or notes that would belong to an older draft', () => {
    currentLocale = 'en';
    const { container } = renderMeter({
      isEvaluating: true,
      toolCosts: [{ id: 'browser', tokens: 3879 }],
      mcpServerCount: 2,
      staleCoreSkillCount: 1,
      catalogPreview: preview(),
      showTurn1Catalog: true,
    });

    expect(screen.getByText('Measuring...')).toBeDefined();
    expect(screen.getByText('Measuring what your selections add to every turn...')).toBeDefined();
    expect(screen.queryByText(/tokens/)).toBeNull();
    expect(screen.queryAllByRole('listitem')).toHaveLength(0);
    expect(screen.queryByText(/MCP server/)).toBeNull();
    expect(screen.queryByText('Turn 1 skill catalog')).toBeNull();
    expect(screen.queryByRole('button')).toBeNull();
    expect(container.querySelector('.animate-pulse')).not.toBeNull();
  });
});

describe('ToolContextCostMeter: dormant skills', () => {
  it('names how many dormant skills still use context and offers to prune them', () => {
    currentLocale = 'en';
    const onSmartPrune = vi.fn();
    renderMeter({ staleCoreSkillCount: 2, onSmartPrune });

    expect(screen.getByText('2 dormant skills are still using context.')).toBeDefined();
    fireEvent.click(screen.getByRole('button', { name: 'Prune dormant skills' }));
    expect(onSmartPrune).toHaveBeenCalledTimes(1);
  });

  it('uses the singular for one dormant skill', () => {
    currentLocale = 'en';
    renderMeter({ staleCoreSkillCount: 1 });

    expect(screen.getByText('1 dormant skill is still using context.')).toBeDefined();
  });

  it('disables the button and says it is pruning while a prune runs', () => {
    currentLocale = 'en';
    renderMeter({ staleCoreSkillCount: 1, isSmartPruning: true });

    const button = screen.getByRole('button', { name: 'Pruning...' });
    expect((button as HTMLButtonElement).disabled).toBe(true);
  });

  it('offers nothing when no core skill is dormant', () => {
    currentLocale = 'en';
    renderMeter({ staleCoreSkillCount: 0 });

    expect(screen.queryByRole('button')).toBeNull();
  });
});

describe('ToolContextCostMeter turn-1 catalog preview', () => {
  it('states the real catalog size and never advises disabling search to save tokens', () => {
    currentLocale = 'en';
    renderMeter({ catalogPreview: preview(), showTurn1Catalog: true });

    expect(screen.getByText('10 inline · 120 on demand · search ON · ~2,780 tokens')).toBeDefined();
    expect(screen.queryByText(/203/)).toBeNull();
  });

  it('is left to the skills card: other cards show only the cost', () => {
    currentLocale = 'en';
    renderMeter({ catalogPreview: preview(), showTurn1Catalog: false });

    expect(screen.queryByText('Turn 1 skill catalog')).toBeNull();
  });

  it('stays quiet when no core skill was pushed out of the inline budget', () => {
    currentLocale = 'en';
    renderMeter({ catalogPreview: preview({ overflow_count: 0 }), showTurn1Catalog: true });

    expect(screen.queryByText(/Move rarely used Core skills/)).toBeNull();
  });

  it('explains the overflow with the real counts when core skills exceed the budget', () => {
    currentLocale = 'en';
    renderMeter({ catalogPreview: preview({ overflow_count: 20, hidden_count: 20 }), showTurn1Catalog: true });

    expect(
      screen.getByText(
        'The first 10 Core skills (alphabetical) fit inline in full. The other 20 are listed by name and loaded on demand. Move rarely used Core skills to Peripheral to make room.',
      ),
    ).toBeDefined();
  });

  it('renders the Chinese copy from the real zh messages', () => {
    currentLocale = 'zh';
    renderMeter({
      catalogPreview: preview({ overflow_count: 3, hidden_count: 3, inline_count: 7 }),
      showTurn1Catalog: true,
    });

    expect(screen.getByText('7 内联 · 3 按需 · search 开启 · 约 2,780 token')).toBeDefined();
    expect(screen.getByText(/前 7 个（按名称排序）完整内联，其余 3 个仅在目录中列出名称/)).toBeDefined();
  });
});

describe('context cost copy in every locale', () => {
  // Every shipped locale file is checked, so a newly added language cannot keep stale copy unnoticed.
  const localesDir = path.resolve(__dirname, '../../../../../../locales');
  const packs = readdirSync(localesDir)
    .filter((file) => file.endsWith('.json'))
    .map((file): [string, ContextCostMessages] => [
      file,
      JSON.parse(readFileSync(path.join(localesDir, file), 'utf-8')),
    ]);

  it.each(packs)('%s keeps every placeholder the component passes', (_path, messages) => {
    const cost = messages.agent.configEditor.contextCost;

    expect(cost.tokens).toContain('{tokens, number}');
    expect(cost.mcpServers).toContain('{count');
    expect(cost.staleSkillsNotice).toContain('{count');
    for (const placeholder of ['{inline}', '{hidden}', '{tokens, number}', '{searchState}']) {
      expect(cost.turn1CatalogSummary).toContain(placeholder);
    }
    for (const placeholder of ['{inline}', '{overflow}']) {
      expect(cost.turn1CatalogOverCapHint).toContain(placeholder);
    }
    expect(cost.turn1CatalogOverCapHint).not.toMatch(/203/);
  });

  // The meter reports measured tokens; the copy of the earlier accuracy forecast must not come back.
  it.each(packs)('%s makes no accuracy or complexity claim', (_path, messages) => {
    const cost = messages.agent.configEditor.contextCost;

    for (const retired of ['loadMeterLabel', 'statusCritical', 'statusHigh', 'statusGood']) {
      expect(cost[retired]).toBeUndefined();
    }
    expect(`${cost.title}${cost.evaluatingHint}`).not.toMatch(/accura|准确|复杂度|complexity/i);
  });

  it.each(packs)('%s names the prune outcome the hook toasts', (_path, messages) => {
    const toast = messages.agent.configPanel.contextCost;

    expect(toast.smartPruneSuccess).toContain('{stale}');
    expect(toast.smartPruneSuccess).toContain('{archived}');
    expect(toast.smartPruneFailed).toBeTruthy();
    expect(toast.smartPruneRunning).toBeTruthy();
  });
});
