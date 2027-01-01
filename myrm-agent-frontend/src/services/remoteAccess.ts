import { apiRequest } from '@/lib/api';
import { isMobileRemoteSurface } from '@/lib/mobileRemotePath';
import type { ActiveSessionsResponse } from '@/services/agentFleet';

export type TunnelStatus = {
  state: 'stopped' | 'starting' | 'running' | 'error';
  publicUrl: string;
  error: string;
  provider: string;
};

export type TailscaleStatus = {
  installed: boolean;
  running: boolean;
  ips: string[];
  fqdn: string | null;
  nodeName: string | null;
  tailnet: string | null;
  user: string | null;
  serveUrl: string | null;
};

export type PairingTokenResponse = {
  token: string;
  mobilePath: string;
  mobileUrl?: string;
};

export type RelayLinkState = 'off' | 'connecting' | 'connected' | 'failed';

export type RelayStatus = {
  state: RelayLinkState;
  configured: boolean;
  baseUrl: string;
  deviceId: string;
  /** Where a phone's link starts; empty unless the relay is connected right now. */
  linkBase: string;
  error: string;
};

/** Omitted fields keep their saved value; a first save needs both the address and the token. */
export type RelaySettingsUpdate = { baseUrl?: string; token?: string; enabled?: boolean };

export const remoteAccessService = {
  async getTunnelStatus(): Promise<TunnelStatus> {
    return apiRequest<TunnelStatus>('/remote-access/tunnel/status');
  },

  async getTailscaleStatus(): Promise<TailscaleStatus> {
    return apiRequest<TailscaleStatus>('/remote-access/tailscale/status');
  },

  // The relay card words every failure itself (and polls the status), so none of these raise the global error toast.
  async getRelayStatus(): Promise<RelayStatus> {
    return apiRequest<RelayStatus>('/remote-access/relay', { silent: true });
  },

  async configureRelay(update: RelaySettingsUpdate): Promise<RelayStatus> {
    return apiRequest<RelayStatus>('/remote-access/relay', {
      method: 'PUT',
      silent: true,
      body: JSON.stringify({
        base_url: update.baseUrl ?? null,
        token: update.token ?? null,
        enabled: update.enabled ?? null,
      }),
    });
  },

  async clearRelay(): Promise<RelayStatus> {
    return apiRequest<RelayStatus>('/remote-access/relay', { method: 'DELETE', silent: true });
  },

  async startTunnel(localPort?: number): Promise<TunnelStatus> {
    return apiRequest<TunnelStatus>('/remote-access/tunnel/start', {
      method: 'POST',
      body: JSON.stringify({ local_port: localPort ?? null }),
    });
  },

  async stopTunnel(): Promise<TunnelStatus> {
    return apiRequest<TunnelStatus>('/remote-access/tunnel/stop', { method: 'POST' });
  },

  async createPairingToken(
    chatId?: string,
    purpose?: 'mobile_hub' | 'mobile_hub_list' | 'browser_takeover',
  ): Promise<PairingTokenResponse> {
    const resolvedPurpose = purpose ?? (chatId ? 'mobile_hub' : 'mobile_hub_list');
    const body = { chat_id: chatId ?? null, purpose: resolvedPurpose };
    if (isMobileRemoteSurface()) {
      const { mobileRemotePost } = await import('@/lib/mobileRemote');
      return mobileRemotePost<PairingTokenResponse>('/api/v1/remote-access/pairing-token', body);
    }
    return apiRequest<PairingTokenResponse>('/remote-access/pairing-token', {
      method: 'POST',
      body: JSON.stringify(body),
    });
  },

  async refreshPairingToken(): Promise<PairingTokenResponse> {
    if (isMobileRemoteSurface()) {
      const { mobileApiRequest } = await import('@/lib/mobileRemote');
      return mobileApiRequest<PairingTokenResponse>('/api/v1/remote-access/pairing-token/refresh', {
        method: 'POST',
      });
    }
    return apiRequest<PairingTokenResponse>('/remote-access/pairing-token/refresh', {
      method: 'POST',
    });
  },

  async getMobileSessions(): Promise<ActiveSessionsResponse> {
    if (isMobileRemoteSurface()) {
      const { mobileApiRequest } = await import('@/lib/mobileRemote');
      return mobileApiRequest<ActiveSessionsResponse>('/api/v1/remote-access/mobile/sessions');
    }
    return apiRequest<ActiveSessionsResponse>('/remote-access/mobile/sessions');
  },

  async getSpawnOptions(): Promise<SpawnOptionsResponse> {
    if (isMobileRemoteSurface()) {
      const { mobileApiRequest } = await import('@/lib/mobileRemote');
      return mobileApiRequest<SpawnOptionsResponse>('/api/v1/remote-access/mobile/spawn-options');
    }
    return apiRequest<SpawnOptionsResponse>('/remote-access/mobile/spawn-options');
  },

  async spawnMobileSession(params: SpawnMobileSessionParams): Promise<SpawnMobileSessionResponse> {
    const body = {
      agent_id: params.agentId,
      project_id: params.projectId ?? null,
      initial_message: params.initialMessage,
    };
    if (isMobileRemoteSurface()) {
      const { mobileRemotePost } = await import('@/lib/mobileRemote');
      return mobileRemotePost<SpawnMobileSessionResponse>('/api/v1/remote-access/mobile/spawn', body);
    }
    return apiRequest<SpawnMobileSessionResponse>('/remote-access/mobile/spawn', {
      method: 'POST',
      body: JSON.stringify(body),
    });
  },
};

export type SpawnOptionAgent = { id: string; name: string; avatar: string | null };
export type SpawnOptionProject = { id: string; name: string; color: string | null };

export type SpawnOptionsResponse = {
  agents: SpawnOptionAgent[];
  projects: SpawnOptionProject[];
  defaultAgentId: string | null;
};

export type SpawnMobileSessionParams = {
  agentId: string;
  projectId?: string;
  initialMessage: string;
};

export type SpawnMobileSessionResponse = {
  chatId: string;
  token: string;
  mobilePath: string;
  mobileUrl?: string;
};
