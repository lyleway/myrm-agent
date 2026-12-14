import type { ExternalAgentConfig } from '@/services/config';

import { DEFAULT_AGENT } from '../externalAgentModel';

/** A saved external-agent entry, with what a test wants different. */
export const stored = (overrides: Partial<ExternalAgentConfig> = {}): ExternalAgentConfig => ({
  ...DEFAULT_AGENT,
  name: 'claude-code',
  command: 'claude',
  ...overrides,
});
