import { describe, expect, it } from 'vitest';

import type { ExternalAgentConfig, ExternalAgentPermissionMode } from '@/services/config';
import {
  cleanAgent,
  effectiveAuthMode,
  envRowProblems,
  memoryNeedsTrustedFolder,
  newEnvRow,
  toDraft,
} from '../externalAgentModel';
import { contract, knownContracts } from './knownAgents';
import { stored } from './storedAgent';

const KNOWN = knownContracts();

describe('toDraft', () => {
  it('turns the stored environment into one editable line per variable', () => {
    const draft = toDraft(stored({ env: { HTTPS_PROXY: 'http://proxy:8080', ANTHROPIC_API_KEY: 'sk-1' } }));

    expect(draft.envRows.map(({ name, value }) => [name, value])).toEqual([
      ['HTTPS_PROXY', 'http://proxy:8080'],
      ['ANTHROPIC_API_KEY', 'sk-1'],
    ]);
    expect(new Set(draft.envRows.map((row) => row.id)).size).toBe(2);
    expect(draft).not.toHaveProperty('env');
  });

  it('has no lines for an agent without an environment', () => {
    expect(toDraft(stored()).envRows).toEqual([]);
  });
});

describe('cleanAgent', () => {
  it('stores the environment as a name to value map and keeps no editing state', () => {
    const draft = {
      ...toDraft(stored()),
      envRows: [newEnvRow(' ANTHROPIC_API_KEY ', 'sk-1'), newEnvRow('HTTPS_PROXY', 'http://proxy:8080')],
    };

    const cleaned = cleanAgent(draft, KNOWN);

    expect(cleaned.env).toEqual({ ANTHROPIC_API_KEY: 'sk-1', HTTPS_PROXY: 'http://proxy:8080' });
    expect(cleaned).not.toHaveProperty('envRows');
  });

  it('leaves blank lines out and stores no environment when nothing is left', () => {
    const cleaned = cleanAgent(
      { ...toDraft(stored({ env: { A: '1' } })), envRows: [newEnvRow(), newEnvRow('', '')] },
      KNOWN,
    );

    expect(cleaned).not.toHaveProperty('env');
  });

  it('keeps a variable that is deliberately empty', () => {
    const cleaned = cleanAgent({ ...toDraft(stored()), envRows: [newEnvRow('NO_PROXY', '')] }, KNOWN);

    expect(cleaned.env).toEqual({ NO_PROXY: '' });
  });

  it('gives back an unchanged agent as it was stored', () => {
    const agent = stored({ args: ['-p'], env: { HTTPS_PROXY: 'http://proxy:8080' }, description: 'd' });

    expect(cleanAgent(toDraft(agent), KNOWN)).toEqual(agent);
  });

  it('keeps the settings of an agent that this form does not edit', () => {
    const agent = { ...stored(), timeout: 600, maxResponseChars: 20000 } as ExternalAgentConfig;

    expect(cleanAgent(toDraft(agent), KNOWN)).toMatchObject({ timeout: 600, maxResponseChars: 20000 });
  });

  it('trims the text, drops blank arguments and replaces a mode that is not on offer', () => {
    const cleaned = cleanAgent(
      {
        ...toDraft(stored({ name: '  claude-code ', command: ' claude ', args: ['-p', '  ', ''] })),
        permissionMode: 'ask' as ExternalAgentPermissionMode,
      },
      KNOWN,
    );

    expect(cleaned).toMatchObject({ name: 'claude-code', command: 'claude', args: ['-p'], permissionMode: 'safe' });
  });

  it('keeps the chosen auth mode where subscription login is allowed', () => {
    expect(cleanAgent(toDraft(stored({ authMode: 'subscription' })), KNOWN, true).authMode).toBe('subscription');
    expect(cleanAgent(toDraft(stored({ authMode: 'api_key' })), KNOWN, true).authMode).toBe('api_key');
    expect(cleanAgent(toDraft(stored({ authMode: undefined })), KNOWN).authMode).toBeUndefined();
  });

  it('stores an API key as the auth mode where subscription login is not allowed', () => {
    expect(cleanAgent(toDraft(stored({ authMode: 'subscription' })), KNOWN, false).authMode).toBe('api_key');
    expect(cleanAgent(toDraft(stored({ authMode: undefined })), KNOWN, false).authMode).toBe('api_key');
  });

  it('stores the mode a custom ACP command asks in, trimmed', () => {
    const agent = stored({ command: 'my-agent', type: 'acp', askMode: '  ask ' });

    expect(cleanAgent(toDraft(agent), KNOWN).askMode).toBe('ask');
  });

  it('stores no mode for a blank one, nor for an agent that has none to name', () => {
    expect(cleanAgent(toDraft(stored({ command: 'my-agent', type: 'acp', askMode: '  ' })), KNOWN)).not.toHaveProperty(
      'askMode',
    );
    for (const agent of [
      stored({ command: 'gemini', type: 'acp', askMode: 'ask' }),
      stored({ command: 'my-agent', type: 'cli', askMode: 'ask' }),
    ]) {
      expect(cleanAgent(toDraft(agent), KNOWN)).not.toHaveProperty('askMode');
    }
  });

  it('stores sharing memory only as the explicit true of a consent', () => {
    expect(cleanAgent(toDraft(stored({ shareMemory: true })), KNOWN).shareMemory).toBe(true);
    expect(cleanAgent(toDraft(stored({ shareMemory: false })), KNOWN)).not.toHaveProperty('shareMemory');
    expect(cleanAgent(toDraft(stored()), KNOWN)).not.toHaveProperty('shareMemory');
  });

  it('does not take a stored value that is not a boolean true for a consent', () => {
    for (const value of ['true', 'yes', 1, {}]) {
      const agent = { ...stored(), shareMemory: value } as unknown as ExternalAgentConfig;

      expect(cleanAgent(toDraft(agent), KNOWN)).not.toHaveProperty('shareMemory');
    }
  });
});

describe('effectiveAuthMode', () => {
  it('defaults to subscription where login is allowed', () => {
    expect(effectiveAuthMode(undefined, true)).toBe('subscription');
    expect(effectiveAuthMode('api_key', true)).toBe('api_key');
  });

  it('is always the API key where login is not allowed', () => {
    expect(effectiveAuthMode(undefined, false)).toBe('api_key');
    expect(effectiveAuthMode('subscription', false)).toBe('api_key');
  });
});

describe('envRowProblems', () => {
  it.each(['A', '_hidden', 'http_proxy', 'ANTHROPIC_API_KEY', 'KEY2'])('accepts the name %s', (name) => {
    expect(envRowProblems([newEnvRow(name, 'v')]).size).toBe(0);
  });

  it.each(['1KEY', 'A-B', 'A B', 'A=B', 'KÉY', 'a.b'])('rejects the name %s as invalid', (name) => {
    const row = newEnvRow(name, 'v');

    expect(envRowProblems([row]).get(row.id)).toBe('invalid');
  });

  it('names a value that has no name', () => {
    const noName = newEnvRow('', 'sk-1');
    const spaces = newEnvRow('   ', 'sk-2');

    const problems = envRowProblems([noName, spaces]);

    expect(problems.get(noName.id)).toBe('missing');
    expect(problems.get(spaces.id)).toBe('missing');
  });

  it('does not complain about a blank line', () => {
    expect(envRowProblems([newEnvRow(), newEnvRow('  ', '')]).size).toBe(0);
  });

  it('points at the later line of a repeated name, even when padded', () => {
    const first = newEnvRow('KEY', '1');
    const second = newEnvRow(' KEY ', '2');

    const problems = envRowProblems([first, second]);

    expect(problems.has(first.id)).toBe(false);
    expect(problems.get(second.id)).toBe('duplicate');
  });
});

describe('memoryNeedsTrustedFolder', () => {
  it('is true for the agent whose entry says so wherever it lives and whatever its extension', () => {
    expect(memoryNeedsTrustedFolder('gemini', KNOWN)).toBe(true);
    expect(memoryNeedsTrustedFolder('/usr/local/bin/gemini', KNOWN)).toBe(true);
    expect(memoryNeedsTrustedFolder('C:\\tools\\gemini.cmd', KNOWN)).toBe(true);
  });

  it('is false for the other agents, for a command that only carries a name, and before the server has answered', () => {
    for (const command of ['claude', 'codex', 'qwen', 'gemini-wrapper', '']) {
      expect(memoryNeedsTrustedFolder(command, KNOWN)).toBe(false);
    }
    expect(memoryNeedsTrustedFolder('gemini', [])).toBe(false);
  });

  it('follows the entry, not the name of the agent', () => {
    const entries = [
      contract('claude', { mcpNeedsTrustedFolder: true }),
      contract('gemini', { mcpNeedsTrustedFolder: false }),
    ];

    expect(memoryNeedsTrustedFolder('claude', entries)).toBe(true);
    expect(memoryNeedsTrustedFolder('gemini', entries)).toBe(false);
  });
});
