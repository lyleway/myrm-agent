import { describe, expect, it } from 'vitest';

import type { ExternalAgentConfig } from '@/services/config';
import {
  DEFAULT_AGENT,
  accountBackend,
  autonomyLimit,
  availablePresets,
  backendKeyFromCommand,
  cleanAgent,
  contractTransport,
  detachAccount,
  isValidAccountName,
  knownBackendOfCommand,
  needsAskMode,
  normalizePermissionMode,
  permissionHintKey,
  requiresFullAutonomy,
  toDraft,
} from '../externalAgentModel';
import { contract, knownContracts, newContract } from './knownAgents';
import { stored } from './storedAgent';

const KNOWN = knownContracts();

describe('permission and backend rules', () => {
  it('keeps a mode on offer and falls back to the safe one for anything else', () => {
    expect(normalizePermissionMode('allow_all')).toBe('allow_all');
    expect(normalizePermissionMode('safe')).toBe('safe');
    expect(normalizePermissionMode('ask')).toBe('safe');
    expect(normalizePermissionMode('bypass')).toBe('safe');
    expect(normalizePermissionMode('')).toBe('safe');
  });

  it.each([
    ['acp', 'anything', 'permissionHintAskNeedsMode'],
    ['app_server', 'anything', 'permissionHintAsk'],
    ['cli', 'claude', 'permissionHintAsk'],
    ['cli', '/opt/bin/claude', 'permissionHintAsk'],
    ['app_server', 'codex', 'permissionHintAsk'],
    ['acp', 'gemini', 'permissionHintAsk'],
    ['acp', 'qwen', 'permissionHintAsk'],
    ['cli', 'aider', 'permissionHintUnrestricted'],
    ['cli', 'codex-wrapper', 'permissionHintUnrestricted'],
    ['cli', '', 'permissionHintUnrestricted'],
  ] as const)('explains what the safe mode means for a %s agent running %s', (type, command, hint) => {
    expect(permissionHintKey(type, command, KNOWN)).toBe(hint);
  });

  it('says a known engine that does not ask gets only Full Autonomy and explains why', () => {
    const noAsk = [contract('gemini'), newContract('pi', 'acp', { asksBeforeActing: false })];

    expect(permissionHintKey('acp', 'pi', noAsk)).toBe('permissionHintNoAsk');
    expect(requiresFullAutonomy('acp', 'pi', noAsk)).toBe(true);
    expect(autonomyLimit('acp', 'pi', noAsk)).toBe('none');
    expect(permissionHintKey('acp', 'gemini', noAsk)).toBe('permissionHintAsk');
    expect(requiresFullAutonomy('acp', 'gemini', noAsk)).toBe(false);
  });

  it('keeps a known engine that asks on the asking hint and host autonomy', () => {
    expect(permissionHintKey('acp', 'gemini', KNOWN)).toBe('permissionHintAsk');
    expect(autonomyLimit('acp', 'gemini', KNOWN)).toBe('host');
  });

  it('says a custom ACP command asks in the mode the user named, once one is named', () => {
    expect(permissionHintKey('acp', 'my-agent', KNOWN, 'ask')).toBe('permissionHintAskDeclared');
    expect(permissionHintKey('acp', 'my-agent', KNOWN, '  ')).toBe('permissionHintAskNeedsMode');
    expect(permissionHintKey('acp', 'gemini', KNOWN, 'ask')).toBe('permissionHintAsk');
  });

  it.each([
    ['cli', 'claude', 'none'],
    ['cli', '/opt/bin/claude', 'none'],
    ['app_server', 'codex', 'sandbox'],
    ['acp', 'gemini', 'host'],
    ['acp', 'qwen', 'host'],
    ['acp', 'my-agent', 'host'],
    ['cli', 'aider', null],
    ['cli', 'codex-wrapper', null],
    ['cli', '', null],
  ] as const)('what Full Autonomy leaves standing for a %s agent running %s: %s', (type, command, limit) => {
    expect(autonomyLimit(type, command, KNOWN)).toBe(limit);
  });

  it('offers no choice for a command-line agent until the server has said which ones it knows', () => {
    expect(autonomyLimit('cli', 'claude', [])).toBeNull();
  });

  it.each([
    ['acp', 'my-agent', true],
    ['acp', 'gemini-wrapper', true],
    ['acp', 'gemini', false],
    ['acp', '/usr/local/bin/qwen', false],
    ['cli', 'my-agent', false],
    ['app_server', 'my-agent', false],
  ] as const)('whether a %s agent running %s needs the mode it asks in: %s', (type, command, needed) => {
    expect(needsAskMode(type, command, KNOWN)).toBe(needed);
  });

  it.each([
    ['claude', 'claude'],
    ['/usr/local/bin/codex', 'codex'],
    ['C:\\tools\\gemini.cmd', 'gemini'],
    ['my-qwen-wrapper', 'qwen'],
    ['aider', null],
  ])('maps the command %s to the login backend %s', (command, backend) => {
    expect(backendKeyFromCommand(command, KNOWN)).toBe(backend);
  });
});

describe('the presets the known agents give', () => {
  it('offers none before the server has answered', () => {
    expect(availablePresets([])).toEqual([]);
  });

  it('offers one preset per known agent, labelled and started as the agent says', () => {
    const presets = availablePresets(KNOWN);

    expect(presets.map((preset) => [preset.key, preset.label])).toEqual([
      ['claude', 'Claude Code'],
      ['codex', 'Codex CLI'],
      ['gemini', 'Gemini CLI'],
      ['qwen', 'Qwen Code'],
      ['kimi', 'Kimi Code'],
      ['opencode', 'OpenCode'],
    ]);
    for (const [index, entry] of KNOWN.entries()) {
      expect(presets[index].config).toEqual({
        ...DEFAULT_AGENT,
        name: entry.defaultName,
        type: entry.transport,
        command: entry.backend,
        description: entry.description,
      });
    }
  });

  it('leaves out the agents the deployment does not run', () => {
    const hosted = [
      contract('claude', { availableInDeployment: false }),
      contract('codex', { availableInDeployment: false }),
      contract('gemini'),
      contract('qwen'),
    ];

    expect(availablePresets(hosted).map((preset) => preset.key)).toEqual(['gemini', 'qwen']);
  });

  it('gives an agent the server starts to report a preset without a change here', () => {
    const [preset] = availablePresets([newContract('aider', 'cli')]);

    expect(preset).toMatchObject({
      key: 'aider',
      label: 'aider agent',
      config: { name: 'aider-cli', command: 'aider', type: 'cli', args: [], description: 'The aider agent' },
    });
  });

  it('starts every agent with the arguments of its own launch: none', () => {
    for (const preset of availablePresets(KNOWN)) {
      expect(preset.config.args, preset.key).toEqual([]);
    }
  });
});

describe('the transport of a known agent', () => {
  it.each([
    ['gemini', 'gemini'],
    ['/usr/local/bin/gemini', 'gemini'],
    ['C:\\tools\\Gemini.CMD', 'gemini'],
    ['qwen', 'qwen'],
    ['claude', 'claude'],
    // A wrapper or adapter that carries an agent's name is a command of its own.
    ['gemini-wrapper', null],
    ['my-qwen-wrapper', null],
    ['claude-code-acp', null],
    ['aider', null],
    ['', null],
  ])('knows the command %s as the agent %s', (command, backend) => {
    expect(knownBackendOfCommand(command, KNOWN)).toBe(backend);
  });

  it('knows no agent before the server has answered, and the one a new entry names after it', () => {
    expect(knownBackendOfCommand('claude', [])).toBeNull();
    expect(knownBackendOfCommand('aider', [...KNOWN, newContract('aider', 'cli')])).toBe('aider');
  });

  it.each([
    ['gemini', 'acp'],
    ['/usr/local/bin/qwen', 'acp'],
    ['claude', 'cli'],
    ['codex.cmd', 'app_server'],
    ['gemini-wrapper', null],
    ['claude-code-acp', null],
    ['aider', null],
  ])('fixes the transport of the command %s to %s', (command, transport) => {
    expect(contractTransport(command, KNOWN)).toBe(transport);
  });

  it('fixes nothing before the server has answered', () => {
    expect(contractTransport('gemini', [])).toBeNull();
  });

  it('stores the fixed transport in place of a stale one', () => {
    const agent = stored({ name: 'gemini-cli', command: 'gemini', type: 'cli' });

    expect(cleanAgent(toDraft(agent), KNOWN).type).toBe('acp');
    expect(cleanAgent(toDraft(agent), []).type).toBe('cli');
  });

  it('starts every preset in the transport its own contract fixes', () => {
    for (const preset of availablePresets(KNOWN)) {
      expect(contractTransport(preset.config.command, KNOWN), preset.key).toBe(preset.config.type);
    }
  });
});

describe('accounts', () => {
  it.each(['work', 'a', 'a-b_c', '0x', 'x'.repeat(32)])('accepts the name %s', (name) => {
    expect(isValidAccountName(name)).toBe(true);
  });

  it.each(['', 'Work', '-lead', '_lead', 'a b', 'a.b', 'a/b', '..', 'x'.repeat(33), 'é', 'work\n'])(
    'refuses the name %j',
    (name) => {
      expect(isValidAccountName(name)).toBe(false);
    },
  );

  it.each([
    ['claude', 'subscription', true, 'claude'],
    ['/opt/bin/codex', undefined, true, 'codex'],
    ['C:\\tools\\gemini.cmd', 'subscription', true, 'gemini'],
    ['claude', 'api_key', true, null],
    ['claude', 'subscription', false, null],
    ['claude-code', 'subscription', true, null],
    ['aider', 'subscription', true, null],
    ['', 'subscription', true, null],
  ] as const)(
    'lets the command %s on %s login (allowed: %s) choose an account of %s',
    (command, mode, allowed, backend) => {
      expect(accountBackend(command, mode, allowed, KNOWN)).toBe(backend);
    },
  );

  it('lets no command choose an account before the server has answered', () => {
    expect(accountBackend('claude', 'subscription', true, [])).toBeNull();
  });

  describe('when stored', () => {
    const work = (overrides: Partial<ExternalAgentConfig> = {}) =>
      stored({ authMode: 'subscription', account: 'work', ...overrides });

    it('keeps the account of a known agent on its subscription login', () => {
      expect(cleanAgent(toDraft(work()), KNOWN, true).account).toBe('work');
    });

    it.each([
      ['an API key', work({ authMode: 'api_key' }), true],
      ['a deployment without subscription login', work(), false],
      ['a command the app does not know', work({ command: 'aider' }), true],
      ['a blank account', work({ account: '' }), true],
    ])('drops the account of an agent on %s', (_label, agent, allowed) => {
      expect(cleanAgent(toDraft(agent), KNOWN, allowed)).not.toHaveProperty('account');
    });

    it('stores an agent without an account as it was', () => {
      expect(cleanAgent(toDraft(stored({ authMode: 'subscription' })), KNOWN, true)).not.toHaveProperty('account');
    });
  });

  describe('when one is removed', () => {
    const agent = (name: string, command: string, account?: string): ExternalAgentConfig =>
      stored({ name, command, ...(account ? { account } : {}) });

    it('detaches it from the agents of that backend that ran as it, and from no other', () => {
      const agents = [
        agent('a', 'claude', 'work'),
        agent('b', 'claude', 'home'),
        agent('c', '/usr/bin/claude', 'work'),
        agent('d', 'codex', 'work'),
        agent('e', 'claude'),
      ];

      const left = detachAccount(agents, 'claude', 'work', KNOWN);

      expect(left.map(({ name, account }) => [name, account])).toEqual([
        ['a', undefined],
        ['b', 'home'],
        ['c', undefined],
        ['d', 'work'],
        ['e', undefined],
      ]);
      expect(left[0]).not.toHaveProperty('account');
      expect(agents[0].account).toBe('work');
    });

    it('hands back the same list when no agent ran as it', () => {
      const agents = [agent('a', 'claude', 'home'), agent('b', 'codex', 'work')];

      expect(detachAccount(agents, 'claude', 'work', KNOWN)).toBe(agents);
    });
  });
});
