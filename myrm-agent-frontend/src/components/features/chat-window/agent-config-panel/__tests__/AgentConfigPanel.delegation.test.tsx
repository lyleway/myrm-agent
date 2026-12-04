/**
 * Direct delegation to an external agent, in the advanced settings of the configuration panel, against the real chat
 * store and the real select.
 *
 * Real scenario: the user opens "details and fine-tuning" and sends the conversation to a CLI agent they enabled; the
 * choice must reach the session configuration the next message is sent with, and the selector must wait for the saved
 * agents instead of deciding before they are known.
 */
import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { ExternalAgentConfig } from '@/services/config';
import useChatStore from '@/store/useChatStore';
import { expectNonNull } from '@/test-utils/expectDefined';

const mocks = vi.hoisted(() => {
  const noop = () => undefined;
  return {
    externalAgents: undefined as { agents: ExternalAgentConfig[] } | undefined,
    /** Whether the manager has read the saved agents yet; `get` answers nothing before that. */
    loaded: true,
    /** What `ensureKeyLoaded` answers; a pending promise models a slow first read. */
    known: undefined as Promise<boolean> | undefined,
    panel: {
      isSavingAgent: false,
      editDialogOpen: false,
      editDialogType: 'skills',
      showTypewriter: false,
      hasSavableConfig: false,
      agentConfig: null,
      actionMode: 'agent',
      isConfigPanelExpanded: true,
      enabledSkills: [],
      enabledMcps: [],
      selectedSkillDetails: [],
      selectedMcpDetails: [],
      currentBuiltinTools: [],
      setEditDialogOpen: noop,
      handleCardClick: noop,
      handleSaveConfig: noop,
      handleSaveAsNewAgent: noop,
      handleTypewriterComplete: noop,
      refreshSkills: noop,
    },
  };
});

vi.mock('@/hooks/agent/useAgentConfigPanel', () => ({ useAgentConfigPanel: () => mocks.panel }));
vi.mock('@/hooks/chat/useChatTurnPrewarm', () => ({
  useChatTurnPrewarm: () => ({ triggerPrewarm: () => Promise.resolve() }),
}));
vi.mock('@/services/config', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/config')>()),
  getConfigSyncManager: () => ({
    get: () => (mocks.loaded ? (mocks.externalAgents ?? null) : null),
    ensureKeyLoaded: () => mocks.known ?? Promise.resolve(true),
  }),
}));
vi.mock('../AgentConfigCards', () => ({ default: () => null }));
vi.mock('../TypewriterWelcome', () => ({ default: () => null }));
vi.mock('../AgentConfigEditDialog', () => ({ default: () => null }));

import AgentConfigPanel from '../AgentConfigPanel';

type User = ReturnType<typeof userEvent.setup>;

function externalAgent(name: string, enabled: boolean): ExternalAgentConfig {
  return { name, type: 'cli', command: name, enabled, permissionMode: 'safe' };
}

/** Opens the select that currently shows `shown` and picks `option` from its list. */
async function pick(user: User, shown: string, option: string) {
  const trigger = screen.getByText(shown).closest('button');
  expectNonNull(trigger, `the select showing "${shown}"`);
  await user.click(trigger);
  await user.click(await screen.findByRole('option', { name: option }));
}

async function optionsOf(user: User, shown: string): Promise<string[]> {
  const trigger = screen.getByText(shown).closest('button');
  expectNonNull(trigger, `the select showing "${shown}"`);
  await user.click(trigger);
  const names = (await screen.findAllByRole('option')).map((item) => item.textContent ?? '');
  await user.keyboard('{Escape}');
  return names;
}

const sessionConfig = () => useChatStore.getState().agentConfig;

/** Lets the saved agents reach the selector before looking for what must not be there. */
const settled = () =>
  act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });

beforeEach(() => {
  mocks.externalAgents = undefined;
  mocks.loaded = true;
  mocks.known = undefined;
  mocks.panel.isConfigPanelExpanded = true;
  useChatStore.setState({ agentConfig: null });
});

describe('direct delegation to an external agent', () => {
  it('is not offered when no external agent is enabled', async () => {
    mocks.externalAgents = { agents: [externalAgent('codex', false)] };

    render(<AgentConfigPanel />);
    await settled();

    expect(screen.queryByText('directDelegate')).toBeNull();
  });

  it('is not offered before the external agents were configured at all', async () => {
    render(<AgentConfigPanel />);
    await settled();

    expect(screen.queryByText('directDelegate')).toBeNull();
  });

  it('is offered once the saved agents are known, however late', async () => {
    mocks.externalAgents = { agents: [externalAgent('claude', true)] };
    mocks.loaded = false;
    let known: (value: boolean) => void = () => {};
    mocks.known = new Promise<boolean>((resolve) => (known = resolve));
    render(<AgentConfigPanel />);
    await settled();
    expect(screen.queryByText('directDelegate')).toBeNull();

    await act(async () => {
      mocks.loaded = true;
      known(true);
    });

    expect(await screen.findByText('directDelegate')).toBeInTheDocument();
  });

  it('lists the enabled agents after the off entry and routes the conversation to the chosen one', async () => {
    mocks.externalAgents = { agents: [externalAgent('claude', true), externalAgent('codex', false)] };
    const user = userEvent.setup();
    render(<AgentConfigPanel />);

    expect(await screen.findByText('directDelegate')).toBeInTheDocument();
    expect(await optionsOf(user, 'directDelegateOff')).toEqual(['directDelegateOff', 'claude']);

    await pick(user, 'directDelegateOff', 'claude');

    expect(sessionConfig()?.forceExternalAgent).toBe('claude');
  });

  it('shows the routed agent and clears the routing with the off entry', async () => {
    mocks.externalAgents = { agents: [externalAgent('claude', true)] };
    useChatStore.setState({
      agentConfig: {
        selectedSkillIds: [],
        selectedMcpNames: [],
        systemPrompt: '',
        useGlobalInstruction: true,
        forceExternalAgent: 'claude',
      },
    });
    const user = userEvent.setup();
    render(<AgentConfigPanel />);
    await screen.findByText('directDelegate');

    await pick(user, 'claude', 'directDelegateOff');

    expect(sessionConfig()?.forceExternalAgent).toBeUndefined();
    expect(screen.getByText('directDelegateOff')).toBeInTheDocument();
  });
});
