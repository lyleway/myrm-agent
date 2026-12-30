import { memo, useEffect, useMemo, useState } from 'react';
import { useLocale, useTranslations } from 'use-intl';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/primitives/dialog';
import { Button } from '@/components/primitives/button';
import { Alert, AlertDescription, AlertTitle } from '@/components/primitives/alert';
import { AlertTriangle, Loader2 } from 'lucide-react';
import {
  getProviderUsage,
  type ProviderBindingSummary,
  type ProviderBindingType,
  type ProviderUsageResponse,
} from '@/services/provider';
import { toast } from '@/hooks/shared/useToast';
import { getBuiltinAgentName } from '@/components/agent/builtin-agent-i18n';
import useProviderStore from '@/store/useProviderStore';
import { listDefaultConfigBindings } from '@/store/config/defaultModelSlots';

export type ProviderRemovalMode = 'delete' | 'disable';

interface DeleteProviderDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  providerId: string;
  providerName: string;
  mode?: ProviderRemovalMode;
  onConfirm: (force: boolean) => Promise<void>;
}

const BINDING_TYPE_LABEL_KEYS: Record<ProviderBindingType, string> = {
  agent_primary: 'bindingTypes.agentPrimary',
  agent_fallback: 'bindingTypes.agentFallback',
  agent_safety_fallback: 'bindingTypes.agentSafetyFallback',
  agent_routing_light: 'bindingTypes.agentRoutingLight',
  agent_routing_reasoning: 'bindingTypes.agentRoutingReasoning',
  agent_moa_preset: 'bindingTypes.agentMoaPreset',
  subagent_preset: 'bindingTypes.subagentPreset',
  default_model_slot: 'bindingTypes.defaultModelSlot',
  cron_job: 'bindingTypes.cronJob',
};

const SLOT_LABEL_KEYS: Record<string, string> = {
  baseModel: 'slotLabels.baseModel',
  liteModel: 'slotLabels.liteModel',
  fastModeModel: 'slotLabels.fastModeModel',
  visionFallbackModel: 'slotLabels.visionFallbackModel',
  videoFallbackModel: 'slotLabels.videoFallbackModel',
  codeModel: 'slotLabels.codeModel',
  longDocModel: 'slotLabels.longDocModel',
  backgroundEvolutionModel: 'slotLabels.backgroundEvolutionModel',
  'routingConfig.lightModel': 'slotLabels.routingLightModel',
  'routingConfig.reasoningModel': 'slotLabels.routingReasoningModel',
};

function mergeServerAndLocalBindings(
  usage: ProviderUsageResponse | null,
  providerId: string,
  localBindings: ReturnType<typeof listDefaultConfigBindings>,
): ProviderBindingSummary[] {
  const merged: ProviderBindingSummary[] = [];
  const seen = new Set<string>();

  const pushUnique = (item: ProviderBindingSummary) => {
    const key = `${item.binding_type}::${item.binding_id}::${item.provider_id}::${item.model}`;
    if (seen.has(key)) {
      return;
    }
    seen.add(key);
    merged.push(item);
  };

  if (usage?.bindings && usage.bindings.length > 0) {
    for (const item of usage.bindings) {
      pushUnique(item);
    }
  } else if (usage?.agents && usage.agents.length > 0) {
    for (const agent of usage.agents) {
      pushUnique({
        binding_type: 'agent_primary',
        binding_id: `${agent.id}:primary`,
        label: agent.name || agent.id,
        provider_id: providerId,
        model: agent.model ?? '',
        deep_link: `/settings/agents?agentId=${encodeURIComponent(agent.id)}#loadout`,
        slot_key: 'primary',
      });
    }
  }

  for (const local of localBindings) {
    const bindingId =
      local.role === 'fallbacks'
        ? `${local.serverKey}.fallbacks[${local.fallbackIndex ?? 0}]`
        : `${local.serverKey}.${local.role}`;
    pushUnique({
      binding_type: 'default_model_slot',
      binding_id: bindingId,
      label: local.serverKey,
      provider_id: local.selection.providerId,
      model: local.selection.model,
      deep_link: '/settings/models?sub=default',
      slot_key: `${local.serverKey}.${local.role}`,
    });
  }

  return merged;
}

export const DeleteProviderDialog = memo<DeleteProviderDialogProps>(
  ({ open, onOpenChange, providerId, providerName, mode = 'delete', onConfirm }) => {
    const t = useTranslations('settings.modelService.deleteProvider');
    const tCommon = useTranslations('common');
    const locale = useLocale();
    const defaultModelConfig = useProviderStore((state) => state.defaultModelConfig);
    const [usage, setUsage] = useState<ProviderUsageResponse | null>(null);
    const [loading, setLoading] = useState(false);
    const [confirming, setConfirming] = useState(false);

    useEffect(() => {
      if (open && providerId) {
        setLoading(true);
        getProviderUsage(providerId)
          .then(setUsage)
          .catch((error: unknown) => {
            console.error('Failed to get provider usage:', error);
            toast({
              title: t('checkFailed'),
              description: error instanceof Error ? error.message : tCommon('unknownError'),
              variant: 'destructive',
            });
          })
          .finally(() => setLoading(false));
      } else {
        setUsage(null);
      }
    }, [open, providerId, t, tCommon]);

    const allBindings = useMemo(() => {
      if (!providerId) {
        return [];
      }
      const localDefaultBindings = listDefaultConfigBindings(defaultModelConfig, providerId);
      return mergeServerAndLocalBindings(usage, providerId, localDefaultBindings);
    }, [usage, providerId, defaultModelConfig]);

    const hasUsage = allBindings.length > 0;
    const isDisable = mode === 'disable';

    const formatBindingLabel = (binding: ProviderBindingSummary): string => {
      if (binding.binding_type === 'default_model_slot') {
        const slotRoot = (binding.slot_key ?? binding.binding_id).replace(/\.(primary|fallback|fallbacks)(\[\d+\])?$/, '');
        const slotKey = SLOT_LABEL_KEYS[slotRoot];
        const baseName = slotKey ? t(slotKey as Parameters<typeof t>[0]) : binding.label;
        const isChain = (binding.slot_key ?? binding.binding_id).includes('.fallbacks');
        const isFallback = !isChain && (binding.slot_key ?? binding.binding_id).endsWith('.fallback');
        if (isChain) {
          return `${baseName} · ${t('slotRoleFallbacks')}`;
        }
        if (isFallback) {
          return `${baseName} · ${t('slotRoleFallback')}`;
        }
        return baseName;
      }
      if (binding.binding_type.startsWith('agent_')) {
        const agentId = binding.binding_id.split(':')[0] ?? binding.binding_id;
        return getBuiltinAgentName(agentId, binding.label || agentId, locale);
      }
      return binding.label;
    };

    const handleConfirm = async (force: boolean) => {
      try {
        setConfirming(true);
        await onConfirm(force);
        onOpenChange(false);
      } catch (error) {
        console.error('Failed to update provider:', error);
        toast({
          title: isDisable ? t('disableFailed') : t('deleteFailed'),
          description: error instanceof Error ? error.message : tCommon('unknownError'),
          variant: 'destructive',
        });
      } finally {
        setConfirming(false);
      }
    };

    return (
      <Dialog open={open} onOpenChange={onOpenChange}>
        <DialogContent className="sm:max-w-[480px]">
          <DialogHeader>
            <DialogTitle>{t(isDisable ? 'disableTitle' : 'title', { name: providerName })}</DialogTitle>
            <DialogDescription>{t(isDisable ? 'disableDescription' : 'description')}</DialogDescription>
          </DialogHeader>

          <div className="py-4">
            {loading ? (
              <div className="flex items-center justify-center py-4">
                <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
              </div>
            ) : hasUsage ? (
              <div className="space-y-4">
                <Alert variant="warning">
                  <AlertTriangle className="h-4 w-4" />
                  <AlertTitle>{t('warningTitle')}</AlertTitle>
                  <AlertDescription>
                    {t(isDisable ? 'disableWarningDescription' : 'warningDescription', { count: allBindings.length })}
                  </AlertDescription>
                </Alert>
                <div className="max-h-[240px] overflow-y-auto rounded-lg border p-3 text-sm bg-muted/30">
                  <ul className="space-y-1.5" data-testid="provider-binding-list">
                    {allBindings.map((binding) => (
                      <li
                        key={`${binding.binding_type}:${binding.binding_id}:${binding.model}`}
                        className="flex flex-wrap items-baseline justify-between gap-2 text-xs"
                      >
                        <div className="min-w-0 flex items-baseline gap-1.5">
                          <span className="shrink-0 rounded bg-muted px-1.5 py-0.5 text-[10px] font-medium text-muted-foreground">
                            {t(BINDING_TYPE_LABEL_KEYS[binding.binding_type] as Parameters<typeof t>[0])}
                          </span>
                          <span className="font-medium text-foreground truncate">{formatBindingLabel(binding)}</span>
                        </div>
                        {binding.model && (
                          <span className="text-muted-foreground font-mono text-[11px] truncate">{binding.model}</span>
                        )}
                      </li>
                    ))}
                  </ul>
                </div>
              </div>
            ) : (
              <p className="text-sm text-muted-foreground">{t(isDisable ? 'safeToDisable' : 'safeToDelete')}</p>
            )}
          </div>

          <DialogFooter className="gap-2 sm:gap-0">
            <Button variant="outline" onClick={() => onOpenChange(false)} disabled={confirming}>
              {t('cancel')}
            </Button>
            <Button
              variant="destructive"
              onClick={() => handleConfirm(hasUsage)}
              disabled={confirming || loading}
            >
              {confirming && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
              {isDisable
                ? hasUsage
                  ? t('forceDisable')
                  : t('disable')
                : hasUsage
                  ? t('forceDelete')
                  : t('delete')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    );
  },
);

DeleteProviderDialog.displayName = 'DeleteProviderDialog';
