/**
 * [INPUT]
 * - ../modelInfoLayering (POS: layered customModelInfo & discoveredModelInfo pure logic)
 * - ../providerTypes::CustomModelInfo, DiscoveredModelInfo (POS: persisted metadata types)
 *
 * [OUTPUT]
 * - Unit tests covering all layered storage scenarios: startup migration idempotency,
 *   URL-switch observation invalidation, repeat imports, explicit false/0 preservation,
 *   override clearing fallback, legacy empty api shell ignoring, and hard-limit capping.
 *
 * [POS]
 * Frontend unit tests verifying physical separation between user overrides (`customModelInfo`)
 * and endpoint observations (`discoveredModelInfo`).
 */

import { describe, expect, it } from 'vitest';
import {
  findDiscoveredModelInfo,
  isLegacyEmptyApiShell,
  makeDiscoveredModelKey,
  migrateDiscoveredModelInfo,
  normalizeEndpointUrl,
  pruneDiscoveredForProvider,
  resolveEffectiveModelInfo,
  sanitizeUserOverrideRecord,
} from '../modelInfoLayering';
import type { CustomModelInfo, DiscoveredModelInfo } from '../providerTypes';

describe('modelInfoLayering', () => {
  describe('endpoint normalization & startup migration idempotency', () => {
    it('strips credentials, query strings, fragments, default ports, and trailing slashes', () => {
      expect(normalizeEndpointUrl('https://user:secret@Example.COM:443/v1/?api-key=sk-123#frag')).toBe(
        'https://example.com/v1',
      );
      expect(normalizeEndpointUrl('http://127.0.0.1:80/v1/')).toBe('http://127.0.0.1/v1');
      expect(normalizeEndpointUrl('http://127.0.0.1:11434/v1/')).toBe('http://127.0.0.1:11434/v1');
    });

    it('migrates discoveredModelInfo idempotently without storing credentials', () => {
      const raw: Record<string, DiscoveredModelInfo> = {
        legacyKey: {
          providerId: 'openai-like',
          apiUrl: 'https://user:pass@proxy.example.test:443/v1/?token=secret',
          model: 'qwen3-vl',
          total_context_tokens: 32768,
          is_hard_limit: true,
          supports_vision: true,
          observedAt: '2026-12-26T00:00:00.000Z',
          source: 'openai_models',
        },
      };
      const remap = (id: string) => (id === 'openai-like' ? 'custom-proxy' : id);

      const first = migrateDiscoveredModelInfo(raw, remap);
      const second = migrateDiscoveredModelInfo(first, remap);

      expect(second).toEqual(first);
      const expectedKey = makeDiscoveredModelKey('custom-proxy', 'https://proxy.example.test/v1', 'qwen3-vl');
      expect(Object.keys(first)).toEqual([expectedKey]);
      expect(first[expectedKey].apiUrl).toBe('https://proxy.example.test/v1');
      expect(JSON.stringify(first)).not.toContain('secret');
      expect(JSON.stringify(first)).not.toContain('pass');
    });
  });

  describe('switching apiUrl invalidates old observations while keeping user overrides', () => {
    it('drops stale endpoint observations on URL change and preserves user customModelInfo', () => {
      const oldUrl = 'http://127.0.0.1:8000/v1';
      const newUrl = 'http://127.0.0.1:9000/v1';
      const oldKey = makeDiscoveredModelKey('local_vllm', oldUrl, 'qwen3-32b');
      const otherKey = makeDiscoveredModelKey('ollama', 'http://127.0.0.1:11434/v1', 'qwen3:8b');

      const discoveredModelInfo: Record<string, DiscoveredModelInfo> = {
        [oldKey]: {
          providerId: 'local_vllm',
          apiUrl: oldUrl,
          model: 'qwen3-32b',
          total_context_tokens: 32768,
          is_hard_limit: true,
          observedAt: '2026-12-26T00:00:00.000Z',
          source: 'openai_models',
        },
        [otherKey]: {
          providerId: 'ollama',
          apiUrl: 'http://127.0.0.1:11434/v1',
          model: 'qwen3:8b',
          total_context_tokens: 16384,
          observedAt: '2026-12-26T00:00:00.000Z',
          source: 'ollama_show',
        },
      };
      const customModelInfo: Record<string, CustomModelInfo> = {
        'local_vllm/qwen3-32b': {
          source: 'user',
          lastUpdated: '2026-12-26T00:00:00.000Z',
          temperature: 0.2,
          supports_vision: true,
        },
      };

      const pruned = pruneDiscoveredForProvider(discoveredModelInfo, 'local_vllm', newUrl);
      expect(pruned[oldKey]).toBeUndefined();
      expect(pruned[otherKey]).toBeDefined();
      expect(findDiscoveredModelInfo(discoveredModelInfo, 'local_vllm', newUrl, 'qwen3-32b')).toBeUndefined();

      const resolved = resolveEffectiveModelInfo({
        providerId: 'local_vllm',
        model: 'qwen3-32b',
        apiUrl: newUrl,
        customModelInfo,
        discoveredModelInfo: pruned,
      });
      expect(resolved?.max_input_tokens).toBeUndefined();
      expect(resolved?.temperature).toBe(0.2);
      expect(resolved?.supports_vision).toBe(true);
    });
  });

  describe('repeat imports, explicit false/0, hard-limit cap, and clearing user overrides', () => {
    it('preserves explicit false and 0 in user overrides and beats endpoint observations on non-hard fields', () => {
      const sanitized = sanitizeUserOverrideRecord({
        supports_vision: false,
        input_cost_per_million: 0,
        output_cost_per_million: 0,
      });
      if (!sanitized) {
        throw new Error('Expected non-null sanitized override');
      }
      expect(sanitized.supports_vision).toBe(false);
      expect(sanitized.input_cost_per_million).toBe(0);
      expect(sanitized.output_cost_per_million).toBe(0);

      const apiUrl = 'https://proxy.example.test/v1';
      const discKey = makeDiscoveredModelKey('proxy', apiUrl, 'vision-free');
      const discoveredModelInfo: Record<string, DiscoveredModelInfo> = {
        [discKey]: {
          providerId: 'proxy',
          apiUrl,
          model: 'vision-free',
          total_context_tokens: 65536,
          supports_vision: true,
          observedAt: '2026-12-26T01:00:00.000Z',
          source: 'openai_models',
        },
      };

      const effective = resolveEffectiveModelInfo({
        providerId: 'proxy',
        model: 'vision-free',
        apiUrl,
        customModelInfo: { 'proxy/vision-free': sanitized },
        discoveredModelInfo,
      });
      expect(effective?.supports_vision).toBe(false);
      expect(effective?.input_cost_per_million).toBe(0);
      expect(effective?.max_input_tokens).toBe(65536);
    });

    it('caps user max_input_tokens by confirmed endpoint hard limit', () => {
      const apiUrl = 'http://127.0.0.1:8000/v1';
      const discKey = makeDiscoveredModelKey('vllm', apiUrl, 'llama3-8b');
      const effective = resolveEffectiveModelInfo({
        providerId: 'vllm',
        model: 'llama3-8b',
        apiUrl,
        customModelInfo: {
          'vllm/llama3-8b': {
            source: 'user',
            lastUpdated: '2026-12-26T00:00:00.000Z',
            max_input_tokens: 128000,
          },
        },
        discoveredModelInfo: {
          [discKey]: {
            providerId: 'vllm',
            apiUrl,
            model: 'llama3-8b',
            total_context_tokens: 32768,
            is_hard_limit: true,
            observedAt: '2026-12-26T00:00:00.000Z',
            source: 'openai_models',
          },
        },
      });
      expect(effective?.max_input_tokens).toBe(32768);
    });

    it('restores discovered metadata when user override is cleared', () => {
      expect(sanitizeUserOverrideRecord({})).toBeNull();
      const apiUrl = 'http://127.0.0.1:11434/v1';
      const discKey = makeDiscoveredModelKey('ollama', apiUrl, 'qwen3:8b');
      const effective = resolveEffectiveModelInfo({
        providerId: 'ollama',
        model: 'qwen3:8b',
        apiUrl,
        customModelInfo: {},
        discoveredModelInfo: {
          [discKey]: {
            providerId: 'ollama',
            apiUrl,
            model: 'qwen3:8b',
            total_context_tokens: 16384,
            supports_function_calling: true,
            observedAt: '2026-12-26T00:00:00.000Z',
            source: 'ollama_show',
          },
        },
      });
      expect(effective?.max_input_tokens).toBe(16384);
      expect(effective?.supports_function_calling).toBe(true);
    });
  });

  describe('legacy source="api" empty shells vs non-empty weak fallback', () => {
    it('ignores standard legacy source="api" all-false empty shells', () => {
      const emptyShell: CustomModelInfo = {
        source: 'api',
        lastUpdated: '2026-01-01T00:00:00.000Z',
        supports_vision: false,
        supports_function_calling: false,
        supports_reasoning: false,
        supports_audio_input: false,
        supports_video_input: false,
      };
      expect(isLegacyEmptyApiShell(emptyShell)).toBe(true);
      expect(
        resolveEffectiveModelInfo({
          providerId: 'proxy',
          model: 'gpt-4o',
          apiUrl: 'https://proxy.example.test/v1',
          customModelInfo: { 'proxy/gpt-4o': emptyShell },
          discoveredModelInfo: {},
        }),
      ).toBeUndefined();
    });

    it('keeps non-empty historical source="api" records as a weak layer below discovered observations', () => {
      const legacyRecord: CustomModelInfo = {
        source: 'api',
        lastUpdated: '2026-01-01T00:00:00.000Z',
        max_input_tokens: 128000,
        input_cost_per_million: 2.5,
        supports_vision: false,
      };
      expect(isLegacyEmptyApiShell(legacyRecord)).toBe(false);

      const apiUrl = 'https://proxy.example.test/v1';
      const discKey = makeDiscoveredModelKey('proxy', apiUrl, 'gpt-4o');
      const effective = resolveEffectiveModelInfo({
        providerId: 'proxy',
        model: 'gpt-4o',
        apiUrl,
        customModelInfo: { 'proxy/gpt-4o': legacyRecord },
        discoveredModelInfo: {
          [discKey]: {
            providerId: 'proxy',
            apiUrl,
            model: 'gpt-4o',
            max_input_tokens: 200000,
            supports_vision: true,
            observedAt: '2026-12-26T00:00:00.000Z',
            source: 'openai_models',
          },
        },
      });
      // Discovered beats weak legacy api on window & vision; legacy price remains as weak fallback.
      expect(effective?.max_input_tokens).toBe(200000);
      expect(effective?.supports_vision).toBe(true);
      expect(effective?.input_cost_per_million).toBe(2.5);
    });
  });
});
