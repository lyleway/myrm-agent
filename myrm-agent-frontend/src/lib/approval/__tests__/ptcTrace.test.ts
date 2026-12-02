import { describe, expect, it } from 'vitest';

import { parsePtcTrace } from '@/lib/approval/ptcTrace';

/**
 * What the harness sends (`script_card.py::script_trace`, after display redaction) for a script that makes a payment,
 * removes two files, fetches from the web, lists items and imports a function no skill answers to. A tool entry
 * carries `spends`, `claims` and `paths` only when they say something.
 */
const WIRE = {
  tools: [
    { tool: 'mcp__shop__create_charge', calls: 1, spends: true },
    {
      tool: 'mcp__files__remove',
      calls: 2,
      claims: { destructiveHint: true },
      paths: ['/home/me/notes/old.md', '/home/me/notes/older.md'],
    },
    { tool: 'mcp__web__fetch', calls: 1, claims: { openWorldHint: true } },
    { tool: 'mcp__demo__list_items', calls: 1 },
    { tool: 'mcp_ghost_skill.haunt', calls: 1 },
  ],
  toolCount: 5,
  callCount: 6,
  highestRisk: 'spend',
  truncated: false,
};

const plain = (tool: string, extra: Record<string, unknown> = {}) => ({ tool, calls: 1, ...extra });

describe('parsePtcTrace', () => {
  it('reads what the harness sends, filling what an entry leaves out', () => {
    expect(parsePtcTrace(WIRE)).toEqual({
      tools: [
        { tool: 'mcp__shop__create_charge', calls: 1, spends: true, claims: {}, paths: [] },
        {
          tool: 'mcp__files__remove',
          calls: 2,
          spends: false,
          claims: { destructiveHint: true },
          paths: ['/home/me/notes/old.md', '/home/me/notes/older.md'],
        },
        { tool: 'mcp__web__fetch', calls: 1, spends: false, claims: { openWorldHint: true }, paths: [] },
        { tool: 'mcp__demo__list_items', calls: 1, spends: false, claims: {}, paths: [] },
        { tool: 'mcp_ghost_skill.haunt', calls: 1, spends: false, claims: {}, paths: [] },
      ],
      toolCount: 5,
      callCount: 6,
      highestRisk: 'spend',
      truncated: false,
    });
  });

  it.each([
    ['nothing', undefined],
    ['null', null],
    ['text', 'trace'],
    ['a number', 7],
    ['a list', []],
    ['an empty object', {}],
    ['a tool list that is not a list', { tools: 'x' }],
    ['an empty tool list', { tools: [] }],
    ['entries without a name', { tools: [{}, { tool: '' }, { tool: 3 }, null, 'x'] }],
  ])('reads no trace from %s', (_what, raw) => {
    expect(parsePtcTrace(raw)).toBeUndefined();
  });

  it('drops an entry without a name and keeps the others', () => {
    const trace = parsePtcTrace({ tools: [{ calls: 2 }, plain('mcp__a__b')], toolCount: 2, callCount: 3 });

    expect(trace?.tools.map((tool) => tool.tool)).toEqual(['mcp__a__b']);
    expect(trace?.toolCount).toBe(2);
  });

  it('keeps a claim only when it is true, and carries no claim the card has no badge for', () => {
    const trace = parsePtcTrace({
      tools: [plain('mcp__a__b', { claims: { destructiveHint: false, openWorldHint: 'yes', readOnlyHint: true } })],
    });

    expect(trace?.tools[0].claims).toEqual({});
  });

  it('reads a payment only when the entry says so', () => {
    const trace = parsePtcTrace({ tools: [plain('a', { spends: 'true' }), plain('b', { spends: true })] });

    expect(trace?.tools.map((tool) => tool.spends)).toEqual([false, true]);
  });

  it.each([
    ['negative', -2, 0],
    ['fractional', 2.9, 2],
    ['not a number', '3', 0],
    ['infinite', Number.POSITIVE_INFINITY, 0],
    ['missing', undefined, 0],
  ])('takes a %s call count as a whole count', (_what, calls, expected) => {
    expect(parsePtcTrace({ tools: [{ tool: 'a', calls }] })?.tools[0].calls).toBe(expected);
  });

  it('lists a file named twice once, so two paths redacted alike do not collide', () => {
    const trace = parsePtcTrace({ tools: [plain('a', { paths: ['/x/***', '/x/a', '/x/***'] })] });

    expect(trace?.tools[0].paths).toEqual(['/x/***', '/x/a']);
  });

  it('keeps only the paths that are text', () => {
    const trace = parsePtcTrace({ tools: [plain('a', { paths: ['/x/a', '', 4, null, '/x/b'] })] });

    expect(trace?.tools[0].paths).toEqual(['/x/a', '/x/b']);
  });

  it('raises a count the payload leaves out or understates to what the listed tools add up to', () => {
    const trace = parsePtcTrace({
      tools: [plain('a', { calls: 3 }), plain('b', { calls: 4 })],
      toolCount: 1,
      callCount: 2,
    });

    expect(trace?.toolCount).toBe(2);
    expect(trace?.callCount).toBe(7);
  });

  it('keeps a payload count that exceeds the listing, and marks the listing truncated', () => {
    const trace = parsePtcTrace({ tools: [plain('a')], toolCount: 25, callCount: 64, truncated: false });

    expect(trace?.toolCount).toBe(25);
    expect(trace?.callCount).toBe(64);
    expect(trace?.truncated).toBe(true);
  });

  it('marks a trace truncated when the harness says so, even if every tool is listed', () => {
    expect(parsePtcTrace({ tools: [plain('a')], toolCount: 1, truncated: true })?.truncated).toBe(true);
    expect(parsePtcTrace({ tools: [plain('a')], toolCount: 1, truncated: 'yes' })?.truncated).toBe(false);
  });

  describe('the highest risk', () => {
    it.each(['spend', 'destructive', 'openWorld', 'none'])(
      "keeps the payload's %s when no listed tool is worse",
      (risk) => {
        expect(parsePtcTrace({ tools: [plain('a')], highestRisk: risk })?.highestRisk).toBe(risk);
      },
    );

    it("covers a tool the payload did not list: the payload's figure stands when it is worse than every listed tool", () => {
      const trace = parsePtcTrace({ tools: [plain('a')], toolCount: 21, highestRisk: 'destructive' });

      expect(trace?.highestRisk).toBe('destructive');
    });

    it('is never lower than a listed tool shows', () => {
      const spend = parsePtcTrace({ tools: [plain('a', { spends: true })], highestRisk: 'none' });
      const destructive = parsePtcTrace({
        tools: [plain('a', { claims: { destructiveHint: true } })],
        highestRisk: 'openWorld',
      });

      expect(spend?.highestRisk).toBe('spend');
      expect(destructive?.highestRisk).toBe('destructive');
    });

    it.each([undefined, 'catastrophic', 3, null])(
      'is read off the listed tools when the payload says %j',
      (claimed) => {
        const trace = parsePtcTrace({
          tools: [plain('a'), plain('b', { claims: { openWorldHint: true } })],
          highestRisk: claimed,
        });

        expect(trace?.highestRisk).toBe('openWorld');
      },
    );

    it('is none when nothing calls for care', () => {
      expect(parsePtcTrace({ tools: [plain('a')] })?.highestRisk).toBe('none');
    });
  });
});
