/**
 * [INPUT]
 * - hooks/settings/useMcpSecurityGate::gateMcpConfigBatch, buildLastScanSummary (POS: MCP security gate)
 * - hooks/shared/useToast (POS: toast notifications)
 * - lib/utils/mcp-config (POS: registry config builder, unique server names)
 * - store/config/types::MCPServiceConfig, MCPScanResult
 *
 * [OUTPUT]
 * - PendingRegistryInstall
 * - useMcpRegistryInstall: install, pendingAck, confirmAck, cancelAck
 *
 * [POS]
 * Settings → MCP → Registry install flow: build the config of a chosen install option, run the static scan, ask for an
 * acknowledgement when the scan found high risks, then add the server and say what is left to do (secrets to add).
 */

import { useCallback, useState } from 'react';
import { useTranslations } from 'next-intl';

import { useToast } from '@/hooks/shared/useToast';
import { buildLastScanSummary, gateMcpConfigBatch } from '@/hooks/settings/useMcpSecurityGate';
import {
  buildMcpConfigFromRegistry,
  formatMcpGateBlockedMessage,
  registryConfigName,
  registryRequiredSecretKeys,
  uniqueMcpName,
  type McpRegistryInstallRequest,
} from '@/lib/utils/mcp-config';
import type { MCPScanResult, MCPServiceConfig } from '@/store/config/types';

export interface PendingRegistryInstall {
  config: MCPServiceConfig;
  /** Only missing if the gate returned no result for the one config it was given. */
  scanResult: MCPScanResult | undefined;
  /** Vault keys the server cannot work without. */
  requiredSecretKeys: string[];
}

interface UseMcpRegistryInstallOptions {
  /** Names of the configured servers: a new server's name must not share an identity with one of them. */
  existingNames: string[];
  addConfig: (config: MCPServiceConfig) => void;
  onInstalled: () => void;
}

export function useMcpRegistryInstall({ existingNames, addConfig, onInstalled }: UseMcpRegistryInstallOptions) {
  const t = useTranslations('settings');
  const { toast } = useToast();
  const [pendingAck, setPendingAck] = useState<PendingRegistryInstall | null>(null);

  const commit = useCallback(
    ({ config, scanResult, requiredSecretKeys }: PendingRegistryInstall) => {
      addConfig(scanResult ? { ...config, lastScanSummary: buildLastScanSummary(scanResult) } : config);
      toast({
        title: t('mcpRegistryInstallSuccess'),
        description:
          requiredSecretKeys.length > 0
            ? t('mcpRegistryInstallNeedsSecretsDesc', { name: config.name, keys: requiredSecretKeys.join(', ') })
            : t('mcpRegistryInstallSuccessDesc', { name: config.name }),
      });
      onInstalled();
    },
    [addConfig, onInstalled, t, toast],
  );

  const install = useCallback(
    async (request: McpRegistryInstallRequest) => {
      const config = buildMcpConfigFromRegistry(
        request,
        uniqueMcpName(registryConfigName(request.server), existingNames),
      );
      const gate = await gateMcpConfigBatch([config]);
      if (gate.blocked) {
        toast({
          title: t('mcpScanBlocked'),
          description: formatMcpGateBlockedMessage(
            { staticFindings: gate.scanResults[0]?.findings, fallback: t('mcpRegistryInstallBlocked') },
            t,
          ),
          variant: 'destructive',
        });
        return;
      }
      const pending: PendingRegistryInstall = {
        config,
        scanResult: gate.needsAcknowledgement?.scanResult ?? gate.scanResults[0],
        requiredSecretKeys: registryRequiredSecretKeys(request.server, request.option),
      };
      if (gate.needsAcknowledgement) {
        setPendingAck(pending);
        return;
      }
      commit(pending);
    },
    [commit, existingNames, t, toast],
  );

  const confirmAck = useCallback(() => {
    if (pendingAck) {
      setPendingAck(null);
      commit(pendingAck);
    }
  }, [commit, pendingAck]);

  const cancelAck = useCallback(() => setPendingAck(null), []);

  return { install, pendingAck, confirmAck, cancelAck };
}
