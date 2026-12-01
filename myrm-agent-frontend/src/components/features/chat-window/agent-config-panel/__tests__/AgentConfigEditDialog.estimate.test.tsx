/**
 * The context cost estimate of the edit dialog.
 *
 * Real scenario: while the user adjusts skills, MCP servers or built-in tools, the dialog asks the server what the
 * draft adds to every turn's context and shows the answer on the cost meter. A slow or failing server must neither
 * leave the meter spinning nor let an old answer overwrite a newer one, and a dialog that is closed (or shows no
 * estimate) asks for nothing. Pruning the stale core skills is in AgentConfigEditDialog.prune.test.tsx.
 */
import { act, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { deferred } from '@/test-utils/deferred';

import type { ConfigCardType } from '../AgentConfigCards';
import { dialogProps, kit, resetKit, skillsPanel, type DialogProps } from './editDialogKit';
import {
  bodyOf,
  completeCosts,
  completePreview,
  estimate,
  fetchMock,
  installFakeServer,
  json,
  requests,
  watched,
} from './editDialogRequests';

const { intl, stableT } = vi.hoisted(() => ({
  intl: { locale: 'en' },
  stableT: Object.assign((key: string) => key, { has: (key: string) => key.trim().length > 0 }),
}));
vi.mock('next-intl', () => ({ useTranslations: () => stableT, useLocale: () => intl.locale }));
vi.mock('next/dynamic', async () => (await import('./editDialogKit')).nextDynamicMock());
vi.mock('@/hooks/billing/useFeatureEntitlements', async () => (await import('./editDialogKit')).entitlementsMock());
vi.mock('@/lib/deploy-mode', async (importOriginal) =>
  (await import('./editDialogKit')).deployModeMock(await importOriginal<typeof import('@/lib/deploy-mode')>()),
);
vi.mock('../ToolContextCostMeter', async () => (await import('./editDialogKit')).costMeterMock());
vi.mock('../SkillsSectionPanel', async () => (await import('./editDialogKit')).skillsPanelMock());
vi.mock('../BuiltinToolsPanel', async () => (await import('./editDialogKit')).builtinToolsPanelMock());
vi.mock('../SubagentsPanel', async () => (await import('./editDialogKit')).subagentsPanelMock());
vi.mock('../InstructionPanel', async () => (await import('./editDialogKit')).instructionPanelMock());

import AgentConfigEditDialog from '../AgentConfigEditDialog';

const ESTIMATE = '/user-agents/evaluate-action-space';
const meter = () => screen.getByTestId('cost-meter');
const tools = (): unknown => JSON.parse(meter().getAttribute('data-tools') ?? 'null');
const answered = (costs: unknown) => waitFor(() => expect(tools()).toEqual(costs));

const NO_COSTS: unknown[] = [];
const OLDER_COSTS = [{ id: 'tts', tokens: 249 }];
const NEWER_COSTS = [{ id: 'memory', tokens: 1822 }];

function show(type: ConfigCardType, overrides: Partial<DialogProps> = {}) {
  return render(<AgentConfigEditDialog {...dialogProps(type, overrides)} />);
}

beforeEach(() => {
  vi.resetAllMocks();
  resetKit();
  intl.locale = 'en';
  vi.spyOn(console, 'error').mockImplementation(() => undefined);
  installFakeServer();
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('AgentConfigEditDialog: context cost estimate', () => {
  it('estimates the draft once the user stops changing it, and shows the answer', async () => {
    fetchMock.mockImplementation(async () => estimate());
    show('skills', { skillConfigs: { s1: { is_core: true } } });
    expect(meter()).toHaveAttribute('data-evaluating', 'true');

    await answered(completeCosts);

    expect(meter()).toHaveAttribute('data-evaluating', 'false');
    expect(meter()).toHaveAttribute('data-mcp', '2');
    expect(JSON.parse(meter().getAttribute('data-preview') ?? 'null')).toEqual(completePreview);
    expect(requests(ESTIMATE)).toHaveLength(1);
    expect(bodyOf(requests(ESTIMATE)[0])).toEqual({
      skill_ids: ['s1'],
      skill_configs: { s1: { is_core: true } },
      mcp_servers: ['docs'],
      enabled_builtin_tools: ['web_search'],
      locale: 'en',
    });
  });

  it('waits until the user has paused for half a second before asking', async () => {
    vi.useFakeTimers();
    fetchMock.mockImplementation(async () => estimate());
    show('skills');

    await act(async () => {
      await vi.advanceTimersByTimeAsync(499);
    });
    expect(requests(ESTIMATE)).toHaveLength(0);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(requests(ESTIMATE)).toHaveLength(1);
  });

  it('sends one request for a burst of changes, carrying the last draft', async () => {
    fetchMock.mockImplementation(async () => estimate());
    show('skills');

    act(() => skillsPanel().setLocalSkillIds(['s1', 's2']));
    act(() => skillsPanel().setLocalSkillIds(['s2']));

    await answered(completeCosts);
    const calls = requests(ESTIMATE);
    expect(calls).toHaveLength(1);
    expect(bodyOf(calls[0])).toMatchObject({ skill_ids: ['s2'] });
  });

  it('estimates the tools the draft will really save, without those the plan lacks', async () => {
    kit.sandbox = true;
    kit.entitlements = { canUseCron: false, canUseVnc: true, isLoading: false };
    fetchMock.mockImplementation(async () => estimate());
    show('builtin_tools', { enabledBuiltinTools: ['web_search', 'cron', 'computer_use'] });

    await waitFor(() => expect(requests(ESTIMATE)).toHaveLength(1));

    expect(bodyOf(requests(ESTIMATE)[0])).toMatchObject({ enabled_builtin_tools: ['web_search', 'computer_use'] });
  });

  it('asks again in the new language when the interface language changes, because tool descriptions follow it', async () => {
    fetchMock.mockImplementation(async () => estimate());
    const { rerender } = show('skills');
    await answered(completeCosts);

    intl.locale = 'zh';
    rerender(<AgentConfigEditDialog {...dialogProps('skills')} />);

    await waitFor(() => expect(requests(ESTIMATE)).toHaveLength(2));
    expect(bodyOf(requests(ESTIMATE)[1])).toMatchObject({ locale: 'zh' });
  });

  it.each(Object.keys(completePreview))(
    'shows no catalog preview when the server leaves out %s, rather than half of one',
    async (field) => {
      const incomplete = Object.fromEntries(Object.entries(completePreview).filter(([key]) => key !== field));
      fetchMock.mockImplementation(async () => estimate({ catalog_preview: incomplete }));
      show('skills');

      await answered(completeCosts);

      expect(meter()).toHaveAttribute('data-preview', 'null');
    },
  );

  it.each([
    ['nothing', null],
    ['text', 'inline'],
    ['a number', 3],
    ['a flag that is not a boolean', { ...completePreview, search_mounted: 'yes' }],
  ])('shows no catalog preview when the server sends %s', async (_name, preview) => {
    fetchMock.mockImplementation(async () => estimate({ catalog_preview: preview }));
    show('skills');

    await answered(completeCosts);

    expect(meter()).toHaveAttribute('data-preview', 'null');
    expect(console.error).not.toHaveBeenCalled();
  });

  it.each([
    ['costs that are text', { tool_costs: 'browser' }],
    ['a cost without tokens', { tool_costs: [{ id: 'browser' }] }],
    ['a cost without an id', { tool_costs: [{ tokens: 12 }] }],
    ['an empty slot among the costs', { tool_costs: [null] }],
    ['a server count that is text', { mcp_server_count: '2' }],
  ])('keeps the previous costs when the server sends %s, without noise', async (_name, answer) => {
    fetchMock.mockImplementation(async () => estimate(answer));
    show('skills');

    await waitFor(() => expect(meter()).toHaveAttribute('data-evaluating', 'false'));

    expect(tools()).toEqual(NO_COSTS);
    expect(meter()).toHaveAttribute('data-mcp', '0');
    expect(console.error).not.toHaveBeenCalled();
  });

  it('reads a draft with nothing to measure as zero costs', async () => {
    fetchMock.mockImplementation(async () => estimate({ tool_costs: [], mcp_server_count: 0 }));
    show('skills');

    await waitFor(() => expect(meter()).toHaveAttribute('data-evaluating', 'false'));

    expect(tools()).toEqual(NO_COSTS);
    expect(meter()).toHaveAttribute('data-mcp', '0');
  });

  it('keeps the previous estimate when the answer carries none', async () => {
    show('skills');

    await waitFor(() => expect(meter()).toHaveAttribute('data-evaluating', 'false'));

    expect(tools()).toEqual(NO_COSTS);
    expect(console.error).not.toHaveBeenCalled();
  });

  it.each([
    ['refuses', async () => json({ detail: 'nope' }, 500)],
    ['cannot be reached', async () => Promise.reject(new TypeError('Failed to fetch'))],
  ])('keeps the previous estimate and stops evaluating when the server %s', async (_name, respond) => {
    fetchMock.mockImplementation(respond);
    show('skills');

    await waitFor(() => expect(meter()).toHaveAttribute('data-evaluating', 'false'));

    expect(tools()).toEqual(NO_COSTS);
  });

  it('lets the newer answer stand when an older request is answered after it', async () => {
    const first = deferred<Response>();
    const second = deferred<Response>();
    const older = watched(estimate({ tool_costs: OLDER_COSTS }));
    const answers = [first, second];
    let asked = 0;
    fetchMock.mockImplementation((url) =>
      url.includes(ESTIMATE) ? answers[asked++].promise : Promise.resolve(json({})),
    );
    show('skills');
    await waitFor(() => expect(requests(ESTIMATE)).toHaveLength(1));

    act(() => skillsPanel().setLocalSkillIds(['s2']));
    await waitFor(() => expect(requests(ESTIMATE)).toHaveLength(2));
    expect(requests(ESTIMATE)[0][1]?.signal?.aborted).toBe(true);
    expect(requests(ESTIMATE)[1][1]?.signal?.aborted).toBe(false);
    await act(async () => {
      second.resolve(estimate({ tool_costs: NEWER_COSTS }));
      await second.promise;
    });
    await answered(NEWER_COSTS);

    await act(async () => {
      first.resolve(older.response);
      await older.settled();
    });

    expect(tools()).toEqual(NEWER_COSTS);
    expect(meter()).toHaveAttribute('data-evaluating', 'false');
  });

  it('keeps evaluating when the draft goes back to one whose old request was overtaken', async () => {
    const first = deferred<Response>();
    const older = watched(estimate({ tool_costs: OLDER_COSTS }));
    const answers = [first, deferred<Response>(), deferred<Response>()];
    let asked = 0;
    fetchMock.mockImplementation((url) =>
      url.includes(ESTIMATE) ? answers[asked++].promise : Promise.resolve(json({})),
    );
    show('skills');
    await waitFor(() => expect(requests(ESTIMATE)).toHaveLength(1));
    act(() => skillsPanel().setLocalSkillIds(['s2']));
    await waitFor(() => expect(requests(ESTIMATE)).toHaveLength(2));
    await act(async () => {
      first.resolve(older.response);
      await older.settled();
    });

    act(() => skillsPanel().setLocalSkillIds(['s1']));

    expect(meter()).toHaveAttribute('data-evaluating', 'true');
    expect(tools()).toEqual(NO_COSTS);
  });

  it('shows it is evaluating again as soon as the draft changes after an answer', async () => {
    fetchMock.mockImplementation(async () => estimate());
    show('skills');
    await waitFor(() => expect(meter()).toHaveAttribute('data-evaluating', 'false'));

    act(() => skillsPanel().setLocalSkillIds(['s2']));

    expect(meter()).toHaveAttribute('data-evaluating', 'true');
    await waitFor(() => expect(meter()).toHaveAttribute('data-evaluating', 'false'));
  });

  it('treats an error page of the server as a refusal, without noise', async () => {
    fetchMock.mockImplementation(async () => new Response('<html>Bad gateway</html>', { status: 502 }));
    show('skills');

    await waitFor(() => expect(meter()).toHaveAttribute('data-evaluating', 'false'));

    expect(tools()).toEqual(NO_COSTS);
    expect(console.error).not.toHaveBeenCalled();
  });

  it('stays quiet about a request it cancelled itself', async () => {
    let asked = 0;
    fetchMock.mockImplementation((url, init) => {
      if (!url.includes(ESTIMATE)) {
        return Promise.resolve(json({}));
      }
      asked += 1;
      if (asked > 1) {
        return Promise.resolve(estimate());
      }
      return new Promise<Response>((_resolve, reject) => {
        init?.signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')));
      });
    });
    show('skills');
    await waitFor(() => expect(requests(ESTIMATE)).toHaveLength(1));

    act(() => skillsPanel().setLocalSkillIds(['s2']));
    await answered(completeCosts);

    expect(console.error).not.toHaveBeenCalled();
  });

  it('asks for nothing while the dialog is closed or on the instruction card, which shows no estimate', () => {
    vi.useFakeTimers();
    show('skills', { open: false });
    show('instruction');

    act(() => {
      vi.advanceTimersByTime(1000);
    });

    expect(requests(ESTIMATE)).toHaveLength(0);
  });
});
