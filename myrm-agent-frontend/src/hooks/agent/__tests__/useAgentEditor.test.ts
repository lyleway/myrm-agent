import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { HIDDEN_SYSTEM_PROMPT, type Agent } from '@/services/agent';
import { DEFAULT_ENABLED_BUILTIN_TOOLS } from '@/store/chat/types';
import { useAgentEditor } from '../useAgentEditor';
import {
  BARE_UPDATE_PAYLOAD,
  DIRTY_CASES,
  FRESH_CREATE_PAYLOAD,
  FULL_UPDATE_PAYLOAD,
  makeAgent,
  makeBareAgent,
  MODEL,
} from './agentEditorFixtures';

const h = vi.hoisted(() => ({
  getAgent: vi.fn(),
  updateAgent: vi.fn(),
  createAgent: vi.fn(),
  toast: vi.fn(),
  invalidateReadiness: vi.fn(async () => {}),
  router: { replace: vi.fn(), push: vi.fn() },
  searchParams: new URLSearchParams(),
  providerState: { defaultModelConfig: null as { baseModel?: { primary?: unknown } } | null },
}));

vi.mock('next/navigation', () => ({
  useRouter: () => h.router,
  useSearchParams: () => h.searchParams,
}));
vi.mock('@/store/useAuthStore', () => ({ default: () => ({ user: { id: 'u1' }, isInitialized: true }) }));
vi.mock('@/store/useProviderStore', () => ({ default: { getState: () => h.providerState } }));
vi.mock('@/hooks/shared/useToast', () => ({ toast: h.toast }));
vi.mock('@/services/agentReadiness', () => ({ invalidateAgentReadiness: h.invalidateReadiness }));
vi.mock('@/services/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/agent')>()),
  getAgent: h.getAgent,
  updateAgent: h.updateAgent,
  createAgent: h.createAgent,
}));
vi.mock('../useAgentResources', () => ({
  useAgentResources: () => ({ enabledSkills: [], selectedSkillDetails: [], selectedMcpDetails: [], enabledMcps: [] }),
}));

const t = (key: string) => key;

async function loadEditor(agent: Agent) {
  h.getAgent.mockResolvedValue(agent);
  const view = renderHook(() => useAgentEditor(agent.id, false, t));
  await waitFor(() => expect(view.result.current.loading).toBe(false));
  return view;
}

describe('useAgentEditor', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    h.providerState.defaultModelConfig = null;
  });

  describe('loading an existing agent', () => {
    it('maps every profile field into the form and starts clean', async () => {
      const { result } = await loadEditor(makeAgent());
      const e = result.current;

      expect(e).toMatchObject({
        name: 'Researcher',
        description: 'Finds things',
        systemPrompt: 'Be precise.',
        selectedGradient: 3,
        selectedSkillIds: ['skill-a'],
        skillConfigs: { 'skill-a': { instance_name: 'alpha' } },
        selectedMcpNames: ['mcp-a'],
        mcpToolSelections: { 'mcp-a': ['tool-1'] },
        autoRestoreDomains: ['example.com'],
        browserSource: 'cloud',
        dialogPolicy: 'auto_dismiss',
        sessionRecording: 'on_failure',
        suggestionPrompts: ['Summarise this'],
        enabledBuiltinTools: ['web_search'],
        modelSelection: MODEL,
        securityOverrides: { allow: ['x'] },
        defaultSecurityPreset: 'accept_edits',
        selectedSubagentIds: ['sub-1'],
        maxIterations: 25,
        workspacePolicy: 'READ_ONLY_SANDBOX',
        engineParams: { temperature: 0.2 },
        openapiServices: [{ name: 'svc', enabled: true }],
        memoryDecayProfile: 'fast',
        memoryExtractionPreset: 'research',
        sessionPolicy: { mode: 'daily', daily_reset_hour: 4, idle_minutes: 30 },
        notifyTargets: [{ channel: 'slack', recipient_id: 'C1' }],
        allowDiscovery: false,
        cronPostRunVerify: true,
        busyInputMode: 'queue',
        snapshotCount: 2,
        useGlobalInstruction: true,
        isReadonly: false,
        hasChanges: false,
        saving: false,
      });
    });

    it('falls back to the editor defaults for an agent without optional fields', async () => {
      const { result } = await loadEditor(makeBareAgent());

      expect(result.current).toMatchObject({
        name: 'Bare',
        description: '',
        systemPrompt: '',
        selectedGradient: 0,
        selectedSkillIds: [],
        skillConfigs: {},
        selectedMcpNames: [],
        mcpToolSelections: {},
        autoRestoreDomains: [],
        browserSource: undefined,
        dialogPolicy: undefined,
        sessionRecording: undefined,
        suggestionPrompts: [],
        enabledBuiltinTools: [...DEFAULT_ENABLED_BUILTIN_TOOLS],
        modelSelection: null,
        securityOverrides: null,
        defaultSecurityPreset: null,
        selectedSubagentIds: [],
        maxIterations: null,
        workspacePolicy: 'INHERIT_REQUESTER',
        engineParams: null,
        openapiServices: [],
        memoryDecayProfile: 'normal',
        memoryExtractionPreset: 'auto',
        sessionPolicy: null,
        notifyTargets: [],
        allowDiscovery: true,
        cronPostRunVerify: false,
        busyInputMode: 'redirect',
        snapshotCount: 0,
        hasChanges: false,
      });
    });

    it('reports a failed load and stops loading', async () => {
      h.getAgent.mockRejectedValue(new Error('boom'));
      const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
      const view = renderHook(() => useAgentEditor('agent-1', false, t));

      await waitFor(() => expect(view.result.current.loading).toBe(false));
      expect(h.toast).toHaveBeenCalledWith({ title: 'agent.loadFailed', variant: 'destructive' });
      expect(view.result.current.agent).toBeNull();
      errorSpy.mockRestore();
    });

    it('treats a built-in agent as read-only', async () => {
      const { result } = await loadEditor(makeAgent({ is_built_in: true }));

      expect(result.current.isReadonly).toBe(true);
      act(() => result.current.setName('Other'));
      await act(async () => {
        await result.current.handleSave();
      });
      expect(h.updateAgent).not.toHaveBeenCalled();
    });
  });

  describe('unsaved change tracking', () => {
    it.each(DIRTY_CASES)('flags a changed $field and clears once it is restored', async ({ change, restore }) => {
      const { result } = await loadEditor(makeAgent());

      act(() => change(result.current));
      expect(result.current.hasChanges).toBe(true);

      act(() => restore(result.current));
      expect(result.current.hasChanges).toBe(false);
    });

    it('does not flag the MCP tool picks or the global-instruction toggle', async () => {
      const { result } = await loadEditor(makeAgent());

      act(() => result.current.handleConfigChange({ mcpToolSelections: { 'mcp-a': [] } }));
      act(() => result.current.handleConfigChange({ useGlobalInstruction: false }));

      expect(result.current.mcpToolSelections).toEqual({ 'mcp-a': [] });
      expect(result.current.useGlobalInstruction).toBe(false);
      expect(result.current.hasChanges).toBe(false);
    });

    it('applies only the keys handleConfigChange receives and clears an empty browser source', async () => {
      const { result } = await loadEditor(makeAgent());

      act(() => result.current.handleConfigChange({ autoRestoreDomains: ['a.com'], browserSource: '' }));

      expect(result.current.autoRestoreDomains).toEqual(['a.com']);
      expect(result.current.browserSource).toBeUndefined();
      expect(result.current.name).toBe('Researcher');
    });

    it('accepts functional updates from the setters', async () => {
      const { result } = await loadEditor(makeAgent());

      act(() => result.current.setSuggestionPrompts((prev) => [...prev, 'More']));

      expect(result.current.suggestionPrompts).toEqual(['Summarise this', 'More']);
    });
  });

  describe('saving an existing agent', () => {
    it('sends the full trimmed profile', async () => {
      const saved = makeAgent({ name: 'Renamed' });
      h.updateAgent.mockResolvedValue({ ...saved, snapshot_saved: true });
      const { result } = await loadEditor(makeAgent());
      h.getAgent.mockResolvedValue(saved);

      act(() => result.current.setName('  Renamed  '));
      await act(async () => {
        await result.current.handleSave();
      });

      expect(h.updateAgent).toHaveBeenCalledWith('agent-1', { ...FULL_UPDATE_PAYLOAD, name: 'Renamed' });
    });

    it('refreshes the agent, resets the baseline and bumps the save version', async () => {
      const saved = makeAgent({ name: 'Renamed' });
      h.updateAgent.mockResolvedValue({ ...saved, snapshot_saved: true });
      const { result } = await loadEditor(makeAgent());
      h.getAgent.mockResolvedValue(saved);

      act(() => result.current.setName('Renamed'));
      expect(result.current.hasChanges).toBe(true);
      await act(async () => {
        await result.current.handleSave();
      });

      expect(h.toast).toHaveBeenCalledWith({ title: 'agent.updateSuccess' });
      expect(h.invalidateReadiness).toHaveBeenCalledWith('agent-1');
      expect(result.current.hasChanges).toBe(false);
      expect(result.current.saveVersion).toBe(1);
      expect(result.current.saving).toBe(false);
      expect(result.current.agent?.name).toBe('Renamed');
    });

    it('sends the empty-collection sentinels the server expects', async () => {
      const bare = makeBareAgent();
      h.updateAgent.mockResolvedValue({ ...bare, snapshot_saved: true });
      const { result } = await loadEditor(bare);

      act(() => result.current.setDescription('  '));
      act(() => result.current.setName('Bare 2'));
      await act(async () => {
        await result.current.handleSave();
      });

      const payload = h.updateAgent.mock.calls[0][1];
      expect(payload).toStrictEqual({ ...BARE_UPDATE_PAYLOAD, name: 'Bare 2' });
    });

    it('warns when the pre-update snapshot could not be saved', async () => {
      h.updateAgent.mockResolvedValue({ ...makeAgent(), snapshot_saved: false });
      const { result } = await loadEditor(makeAgent());

      act(() => result.current.setName('Other'));
      await act(async () => {
        await result.current.handleSave();
      });

      expect(h.toast).toHaveBeenCalledWith({
        title: 'agent.snapshotSaveFailed',
        description: 'agent.snapshotSaveFailedDesc',
        variant: 'destructive',
      });
    });

    it('keeps the subagent rebind hint until it is dismissed after a save', async () => {
      h.updateAgent.mockResolvedValue({ ...makeAgent(), snapshot_saved: true });
      const { result } = await loadEditor(makeAgent());
      expect(result.current.subagentRebindHint).toBe(false);

      act(() => result.current.setSelectedSubagentIds([]));
      expect(result.current.subagentRebindHint).toBe(true);

      await act(async () => {
        await result.current.handleSave();
      });
      expect(result.current.subagentRebindHint).toBe(true);

      act(() => result.current.dismissSubagentRebindHint());
      expect(result.current.subagentRebindHint).toBe(false);
    });

    it('rejects a blank name without calling the server', async () => {
      const { result } = await loadEditor(makeAgent());

      act(() => result.current.setName('   '));
      await act(async () => {
        await result.current.handleSave();
      });

      expect(h.toast).toHaveBeenCalledWith({ title: 'agent.nameRequired', variant: 'destructive' });
      expect(h.updateAgent).not.toHaveBeenCalled();
    });

    it('reports a failed save, rethrows and leaves the editor dirty', async () => {
      h.updateAgent.mockRejectedValue(new Error('nope'));
      const { result } = await loadEditor(makeAgent());

      act(() => result.current.setName('Other'));
      let caught: unknown;
      await act(async () => {
        try {
          await result.current.handleSave();
        } catch (error) {
          caught = error;
        }
      });

      expect(caught).toBeInstanceOf(Error);
      expect(h.toast).toHaveBeenCalledWith({
        title: 'agent.operationFailed',
        description: 'nope',
        variant: 'destructive',
      });
      expect(result.current.saving).toBe(false);
      expect(result.current.hasChanges).toBe(true);
    });

    it('saves pending changes before opening the chat', async () => {
      h.updateAgent.mockResolvedValue({ ...makeAgent(), snapshot_saved: true });
      const { result } = await loadEditor(makeAgent());

      act(() => result.current.setName('Other'));
      await act(async () => {
        await result.current.handleStartChat();
      });

      expect(h.updateAgent).toHaveBeenCalledTimes(1);
      expect(h.router.push).toHaveBeenCalledWith('/?agent_id=agent-1');
    });

    it('opens the chat without saving when nothing changed', async () => {
      const { result } = await loadEditor(makeAgent());

      await act(async () => {
        await result.current.handleStartChat();
      });

      expect(h.updateAgent).not.toHaveBeenCalled();
      expect(h.router.push).toHaveBeenCalledWith('/?agent_id=agent-1');
    });
  });

  describe('creating an agent', () => {
    it('sends undefined for empty collections and routes to the new agent', async () => {
      h.createAgent.mockResolvedValue(makeAgent({ id: 'created-1' }));
      const { result } = renderHook(() => useAgentEditor(null, true, t));

      act(() => result.current.setName(' Fresh '));
      await act(async () => {
        await result.current.handleSave();
      });

      expect(h.createAgent).toHaveBeenCalledWith({ ...FRESH_CREATE_PAYLOAD, name: 'Fresh' });
      expect(h.toast).toHaveBeenCalledWith({ title: 'agent.createSuccess' });
      expect(h.router.replace).toHaveBeenCalledWith('/settings/agents?agentId=created-1');
      expect(h.updateAgent).not.toHaveBeenCalled();
    });

    it('prefills the default model without marking the form dirty', async () => {
      h.providerState.defaultModelConfig = { baseModel: { primary: MODEL } };
      const { result } = renderHook(() => useAgentEditor(null, true, t));

      await waitFor(() => expect(result.current.modelSelection).toEqual(MODEL));
      expect(result.current.hasChanges).toBe(false);
      expect(result.current.loading).toBe(false);
    });
  });

  describe('system prompt reveal', () => {
    it('loads the real prompt of a hidden one', async () => {
      const { result } = await loadEditor(makeAgent({ system_prompt: HIDDEN_SYSTEM_PROMPT }));
      expect(result.current.isSystemPromptHidden).toBe(true);
      h.getAgent.mockResolvedValue(makeAgent({ system_prompt: 'Secret prompt' }));

      await act(async () => {
        await result.current.handleShowSystemPrompt();
      });

      expect(h.getAgent).toHaveBeenLastCalledWith('agent-1', true);
      expect(result.current.systemPrompt).toBe('Secret prompt');
      expect(result.current.isSystemPromptHidden).toBe(false);
      expect(result.current.loadingSystemPrompt).toBe(false);
    });

    it('tells a non-owner they cannot view the prompt', async () => {
      const { result } = await loadEditor(makeAgent());
      h.getAgent.mockRejectedValue({ response: { status: 403 } });

      await act(async () => {
        await result.current.handleShowSystemPrompt();
      });

      expect(h.toast).toHaveBeenCalledWith({
        title: 'error',
        description: 'agent.onlyOwnerCanViewPrompt',
        variant: 'destructive',
      });
    });
  });
});
