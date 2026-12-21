'use client';

import { memo, useState, useRef, useEffect, useCallback } from 'react';
import { useTranslations } from 'next-intl';
import { Trash2, Eye, EyeOff, Pencil, Copy, ShieldCheck } from 'lucide-react';
import { cn } from '@/lib/utils/classnameUtils';
import { ApiKeyConfig, CredentialPoolStrategy } from '@/store/config/providerTypes';
import { toast } from '@/hooks/shared/useToast';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/primitives/tooltip';
import { writeToClipboard } from '@/lib/utils/clipboardUtils';
import { validateExternalSecretReference } from '@/services/llm-config';
import { CredentialPoolStatsPanel } from './CredentialPoolStatsPanel';
import {
  HealthBadge,
  isExternalSecretRef,
  type KeyHealthState,
  NewApiKeyForm,
  RemarkPopover,
} from './ApiKeyManagerParts';

interface ApiKeyManagerProps {
  /**
   * The provider the keys belong to. One instance serves every provider the person opens in turn: what is typed into
   * the add-key form belongs to this provider and is dropped when it changes, while what was learned about each key
   * (its health, whether it was probed) is kept under the key's id.
   */
  providerId: string;
  apiKeys: ApiKeyConfig[];
  onChange: (apiKeys: ApiKeyConfig[]) => void;
  /** Lightweight probe to verify a single API key. Returns reachability result. */
  onProbeKey?: (apiKey: string) => Promise<{ reachable: boolean; error?: string | null; latency_ms?: number | null }>;
  credentialPoolStrategy?: CredentialPoolStrategy;
  onStrategyChange?: (strategy: CredentialPoolStrategy) => void;
}

const STRATEGY_OPTIONS: { value: CredentialPoolStrategy; labelKey: string; descKey: string }[] = [
  { value: 'round_robin', labelKey: 'strategyRoundRobin', descKey: 'strategyRoundRobinDesc' },
  { value: 'fill_first', labelKey: 'strategyFillFirst', descKey: 'strategyFillFirstDesc' },
  { value: 'least_used', labelKey: 'strategyLeastUsed', descKey: 'strategyLeastUsedDesc' },
  { value: 'random', labelKey: 'strategyRandom', descKey: 'strategyRandomDesc' },
];

const ApiKeyManager = memo<ApiKeyManagerProps>(
  ({ providerId, apiKeys, onChange, onProbeKey, credentialPoolStrategy, onStrategyChange }) => {
    const t = useTranslations('settings.modelService');
    const [showKeys, setShowKeys] = useState<Record<string, boolean>>({});
    const [editingRemarkId, setEditingRemarkId] = useState<string | null>(null);
    const [healthMap, setHealthMap] = useState<Record<string, KeyHealthState>>({});
    const autoProbedKeysRef = useRef<Set<string>>(new Set());

    const probeKeyHealth = useCallback(
      async (keyId: string, keyValue: string) => {
        if (!onProbeKey) {
          return;
        }
        setHealthMap((prev) => ({ ...prev, [keyId]: { status: 'checking' } }));
        try {
          const result = await onProbeKey(keyValue);
          setHealthMap((prev) => ({
            ...prev,
            [keyId]: result.reachable
              ? { status: 'valid', latencyMs: result.latency_ms ?? undefined }
              : { status: 'invalid', error: result.error ?? undefined },
          }));
        } catch {
          setHealthMap((prev) => ({
            ...prev,
            [keyId]: { status: 'invalid', error: 'Probe failed' },
          }));
        }
      },
      [onProbeKey],
    );

    // Automatically probe active API keys when component mounts or when keys list changes
    useEffect(() => {
      if (!onProbeKey || !apiKeys || apiKeys.length === 0) {
        return;
      }

      apiKeys.forEach((apiKey) => {
        if (apiKey.isActive && !autoProbedKeysRef.current.has(apiKey.id)) {
          autoProbedKeysRef.current.add(apiKey.id);
          probeKeyHealth(apiKey.id, apiKey.key);
        }
      });
    }, [apiKeys, onProbeKey, probeKeyHealth]);

    const toggleShowKey = (id: string) => {
      setShowKeys((prev) => ({ ...prev, [id]: !prev[id] }));
    };

    const handleAddKey = (key: string) => {
      const newApiKey: ApiKeyConfig = {
        id: `key_${Date.now()}`,
        key,
        remark: t('defaultKeyRemark'),
        isActive: true,
      };

      onChange([...(apiKeys ?? []), newApiKey]);

      if (onProbeKey) {
        probeKeyHealth(newApiKey.id, newApiKey.key);
      }
    };

    const handleRemoveKey = (id: string) => {
      const updated = (apiKeys ?? []).filter((k) => k.id !== id);
      if (updated.length > 0 && !updated.some((k) => k.isActive)) {
        updated[0].isActive = true;
      }
      onChange(updated);
      setHealthMap((prev) => {
        const next = { ...prev };
        delete next[id];
        return next;
      });
    };

    const handleToggleActive = (id: string) => {
      const target = (apiKeys ?? []).find((k) => k.id === id);
      if (!target) {
        return;
      }

      if (target.isActive) {
        const activeCount = (apiKeys ?? []).filter((k) => k.isActive).length;
        if (activeCount <= 1) {
          return;
        }
      }

      onChange((apiKeys ?? []).map((k) => (k.id === id ? { ...k, isActive: !k.isActive } : k)));
    };

    const handleUpdateRemark = (id: string, remark: string) => {
      onChange((apiKeys ?? []).map((k) => (k.id === id ? { ...k, remark } : k)));
      setEditingRemarkId(null);
    };

    const maskKey = (key: string) => {
      if (key.length <= 8) {
        return '••••••••';
      }
      return '•'.repeat(key.length);
    };

    const handleCopyKey = async (key: string) => {
      try {
        await writeToClipboard(key);
        toast({
          title: t('copySuccess'),
          duration: 3000,
        });
      } catch {
        // silent
      }
    };

    const activeCount = (apiKeys ?? []).filter((k) => k.isActive).length;

    const handleValidateExternal = async (ref: string) => {
      const res = await validateExternalSecretReference(ref);
      if (res.valid) {
        toast({
          title: t('externalSecretValid', { preview: res.masked_preview || '***' }),
          duration: 4000,
        });
      } else {
        toast({
          title: t('externalSecretInvalid', { error: res.error || t('keyInvalid') }),
          duration: 5000,
        });
      }
    };

    return (
      <div className="space-y-4">
        {/* Pool status indicator + strategy selector */}
        {activeCount > 1 && (
          <div className="flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-primary/5 border border-primary/20 text-xs">
            <div className="flex items-center gap-2 text-primary">
              <div className="w-1.5 h-1.5 rounded-full bg-primary animate-pulse" />
              {t('keyPoolActive', { count: activeCount })}
            </div>
            {onStrategyChange && (
              <Tooltip>
                <TooltipTrigger asChild>
                  <select
                    value={credentialPoolStrategy ?? 'round_robin'}
                    onChange={(e) => onStrategyChange(e.target.value as CredentialPoolStrategy)}
                    className="text-xs bg-background border border-primary/30 rounded-md px-2 py-1 text-primary cursor-pointer hover:border-primary/60 focus:outline-none focus:ring-1 focus:ring-primary/40 transition-colors"
                  >
                    {STRATEGY_OPTIONS.map((opt) => (
                      <option key={opt.value} value={opt.value}>
                        {t(opt.labelKey)}
                      </option>
                    ))}
                  </select>
                </TooltipTrigger>
                <TooltipContent side="bottom" className="max-w-[260px]">
                  {t(
                    STRATEGY_OPTIONS.find((o) => o.value === (credentialPoolStrategy ?? 'round_robin'))?.descKey ??
                      'strategyRoundRobinDesc',
                  )}
                </TooltipContent>
              </Tooltip>
            )}
          </div>
        )}

        {/* Runtime pool observability & cooldown management */}
        <CredentialPoolStatsPanel hasMultipleKeys={activeCount > 1} />

        {/* Key list */}
        {(apiKeys?.length ?? 0) > 0 && (
          <div className="space-y-3">
            {(apiKeys ?? []).map((apiKey, idx) => (
              <div
                key={apiKey.id || `apikey-${idx}`}
                className={cn(
                  'p-4 rounded-xl border transition-all duration-200',
                  apiKey.isActive
                    ? 'border-primary/50 bg-primary/5'
                    : 'border-border/50 bg-background/50 hover:border-border opacity-60',
                )}
              >
                {/* Row 1: toggle, remark, health, actions */}
                <div className="flex items-center justify-between mb-3">
                  <div className="flex items-center gap-3">
                    {/* Toggle switch */}
                    <button
                      type="button"
                      onClick={() => handleToggleActive(apiKey.id)}
                      className={cn(
                        'relative w-9 h-5 rounded-full transition-all duration-200 flex-shrink-0',
                        apiKey.isActive ? 'bg-accent-warm' : 'bg-border',
                      )}
                      aria-label={apiKey.isActive ? t('keyEnabled') : t('keyDisabled')}
                      title={apiKey.isActive ? t('keyEnabled') : t('keyDisabled')}
                    >
                      <div
                        className={cn(
                          'absolute top-0.5 w-4 h-4 rounded-full bg-white transition-all duration-200',
                          apiKey.isActive ? 'left-[18px]' : 'left-0.5',
                        )}
                      />
                    </button>

                    {/* Remark */}
                    <div className="relative flex items-center gap-1.5">
                      <span className="text-sm text-muted-foreground">{apiKey.remark || t('defaultKeyRemark')}</span>
                      <button
                        onClick={() => setEditingRemarkId(apiKey.id)}
                        className="p-1 text-muted-foreground hover:text-foreground hover:bg-accent rounded transition-colors"
                        title={t('remarkPlaceholder')}
                      >
                        <Pencil className="w-3 h-3" />
                      </button>
                      {editingRemarkId === apiKey.id && (
                        <RemarkPopover
                          remark={apiKey.remark}
                          onSave={(remark) => handleUpdateRemark(apiKey.id, remark)}
                          onClose={() => setEditingRemarkId(null)}
                        />
                      )}
                    </div>

                    {/* Health badge */}
                    {healthMap[apiKey.id] && (
                      <HealthBadge
                        health={healthMap[apiKey.id]}
                        onRetry={
                          healthMap[apiKey.id].status === 'invalid'
                            ? () => probeKeyHealth(apiKey.id, apiKey.key)
                            : undefined
                        }
                      />
                    )}
                  </div>

                  <button
                    onClick={() => handleRemoveKey(apiKey.id)}
                    className="p-2 text-muted-foreground hover:text-destructive-text hover:bg-destructive/10 rounded-lg transition-colors"
                    title={t('removeKey')}
                  >
                    <Trash2 className="w-4 h-4" />
                  </button>
                </div>

                {/* Row 2: key value */}
                <div className="flex items-center gap-2 sm:gap-3 w-full">
                  <code className="flex-1 min-w-0 block text-xs sm:text-sm text-foreground font-mono bg-secondary/50 px-3 py-2 rounded-lg overflow-x-auto whitespace-nowrap">
                    {showKeys[apiKey.id] ? apiKey.key : maskKey(apiKey.key)}
                  </code>
                  <div className="flex items-center gap-1 flex-shrink-0">
                    {isExternalSecretRef(apiKey.key) && (
                      <Tooltip>
                        <TooltipTrigger asChild>
                          <button
                            type="button"
                            onClick={() => handleValidateExternal(apiKey.key)}
                            className="px-2 py-1 text-[11px] font-medium rounded bg-primary/10 text-primary border border-primary/20 hover:bg-primary/20 transition-colors"
                          >
                            {t('validateExternalKey')}
                          </button>
                        </TooltipTrigger>
                        <TooltipContent>{t('externalSecretDesc')}</TooltipContent>
                      </Tooltip>
                    )}
                    <Tooltip>
                      <TooltipTrigger asChild>
                        <span className="p-2 text-emerald-500 dark:text-emerald-400 cursor-default">
                          <ShieldCheck className="w-4 h-4" />
                        </span>
                      </TooltipTrigger>
                      <TooltipContent>{t('encryptedLocallyDesc')}</TooltipContent>
                    </Tooltip>
                    <button
                      onClick={() => handleCopyKey(apiKey.key)}
                      className="p-2 text-muted-foreground hover:text-foreground hover:bg-accent rounded-lg transition-colors"
                      title={t('copyKey')}
                    >
                      <Copy className="w-[18px] h-[18px]" />
                    </button>
                    <button
                      onClick={() => toggleShowKey(apiKey.id)}
                      className="p-2 text-muted-foreground hover:text-foreground hover:bg-accent rounded-lg transition-colors"
                    >
                      {showKeys[apiKey.id] ? (
                        <EyeOff className="w-[18px] h-[18px]" />
                      ) : (
                        <Eye className="w-[18px] h-[18px]" />
                      )}
                    </button>
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}

        {/* Add new key: keyed by provider so a typed-in key never reaches the next provider's form */}
        <NewApiKeyForm key={providerId} onAdd={handleAddKey} />
      </div>
    );
  },
);

ApiKeyManager.displayName = 'ApiKeyManager';

export default ApiKeyManager;
