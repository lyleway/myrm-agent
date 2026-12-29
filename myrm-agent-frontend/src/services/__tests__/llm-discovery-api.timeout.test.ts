import { beforeEach, describe, expect, it, vi } from 'vitest';

const apiRequest = vi.hoisted(() => vi.fn());

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  apiRequest,
}));

import {
  clampDiscoveryTimeoutSeconds,
  discoverModelsFromEndpoint,
} from '../llm-discovery-api';

describe('discoverModelsFromEndpoint — R8 timeout forwarding and client HTTP deadline alignment', () => {
  beforeEach(() => {
    apiRequest.mockReset();
    apiRequest.mockResolvedValue({
      success: true,
      normalized_api_url: 'https://gw.example.test/v1',
      models: ['m1'],
    });
  });

  it('uses 8s default (18,000ms client timeout) and omits timeout_seconds when unconfigured', async () => {
    await discoverModelsFromEndpoint('https://gw.example.test/v1', 'sk-test');

    expect(apiRequest).toHaveBeenCalledTimes(1);
    const [url, init] = apiRequest.mock.calls[0] as [string, { body: string; timeout: number }];
    expect(url).toBe('/integrations/llm/discover-models');
    expect(init.timeout).toBe(18_000);
    expect(JSON.parse(init.body)).not.toHaveProperty('timeout_seconds');
  });

  it('forwards 45s timeout_seconds and sets client timeout to 55,000ms (never killed by 30s default)', async () => {
    await discoverModelsFromEndpoint('https://gw.example.test/v1', 'sk-test', {
      providerId: 'custom_gw',
      timeoutSeconds: 45,
    });

    const [, init] = apiRequest.mock.calls[0] as [string, { body: string; timeout: number }];
    expect(init.timeout).toBe(55_000);
    expect(JSON.parse(init.body)).toMatchObject({
      api_url: 'https://gw.example.test/v1',
      provider_id: 'custom_gw',
      timeout_seconds: 45,
    });
  });

  it('clamps out-of-range timeoutSeconds to [3, 60] and aligns client timeout to effective + 10s', async () => {
    expect(clampDiscoveryTimeoutSeconds(0.5)).toBe(3);
    expect(clampDiscoveryTimeoutSeconds(600)).toBe(60);

    await discoverModelsFromEndpoint('https://gw.example.test/v1', 'sk-test', { timeoutSeconds: 0.5 });
    const [, lowInit] = apiRequest.mock.calls[0] as [string, { body: string; timeout: number }];
    expect(JSON.parse(lowInit.body).timeout_seconds).toBe(3);
    expect(lowInit.timeout).toBe(13_000);

    await discoverModelsFromEndpoint('https://gw.example.test/v1', 'sk-test', { timeoutSeconds: 600 });
    const [, highInit] = apiRequest.mock.calls[1] as [string, { body: string; timeout: number }];
    expect(JSON.parse(highInit.body).timeout_seconds).toBe(60);
    expect(highInit.timeout).toBe(70_000);
  });
});
