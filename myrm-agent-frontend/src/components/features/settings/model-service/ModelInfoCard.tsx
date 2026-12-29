'use client';

import { memo, useState, useEffect, useCallback, useMemo } from 'react';
import { useTranslations } from 'use-intl';
import { Eye, Wrench, Brain, Headphones, Video, Save, HelpCircle, BarChart3 } from 'lucide-react';
import JsonEditor from '@/components/features/settings/JsonEditor';
import TemperatureSlider from '@/components/features/settings/default-model/TemperatureSlider';
import { cn } from '@/lib/utils/classnameUtils';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/primitives/dialog';
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/components/primitives/tooltip';
import useProviderStore from '@/store/useProviderStore';
import type { CustomModelInfo, CustomProviderType } from '@/store/config/providerTypes';
import { sanitizeUserOverrideRecord } from '@/store/config/modelInfoLayering';
import { getModelsForProvider, mapToCustomModelInfo, type ModelsDevModel } from '@/services/models-dev';
import { toast } from '@/hooks/shared/useToast';

interface ModelInfoCardProps {
  providerId: string;
  model: string;
  providerType?: CustomProviderType;
  apiUrl?: string;
  apiKey?: string;
  discoveryTimeoutSeconds?: number;
  onClose?: () => void;
}

const CapabilityIcon = memo<{
  enabled?: boolean;
  icon: React.ReactNode;
  label: string;
}>(({ enabled, icon, label }) => (
  <TooltipProvider>
    <Tooltip>
      <TooltipTrigger asChild>
        <div
          className={cn(
            'flex items-center justify-center w-8 h-8 rounded-lg transition-all',
            enabled ? 'bg-primary/15 text-foreground' : 'bg-muted text-muted-foreground/20',
          )}
        >
          {icon}
        </div>
      </TooltipTrigger>
      <TooltipContent>
        <span>{label}</span>
      </TooltipContent>
    </Tooltip>
  </TooltipProvider>
));
CapabilityIcon.displayName = 'CapabilityIcon';

const EditableField = memo<{
  label: string;
  value: string | number | undefined;
  type?: 'text' | 'number';
  placeholder?: string;
  tooltip?: string;
  onChange: (value: string) => void;
}>(({ label, value, type = 'text', placeholder, tooltip, onChange }) => (
  <div className="flex items-center justify-between py-2 border-b border-border/50 last:border-b-0">
    <div className="flex items-center gap-1">
      <span className="text-sm text-muted-foreground">{label}</span>
      {tooltip && (
        <TooltipProvider>
          <Tooltip>
            <TooltipTrigger asChild>
              <HelpCircle className="w-3.5 h-3.5 text-muted-foreground/50 cursor-help" />
            </TooltipTrigger>
            <TooltipContent>
              <span>{tooltip}</span>
            </TooltipContent>
          </Tooltip>
        </TooltipProvider>
      )}
    </div>
    <input
      type={type}
      value={value ?? ''}
      onChange={(e) => onChange(e.target.value)}
      placeholder={placeholder}
      className="w-32 px-2 py-1 text-sm text-right bg-background border border-border rounded focus:outline-none focus:ring-1 focus:ring-primary"
    />
  </div>
));
EditableField.displayName = 'EditableField';

const ModelInfoCard = memo<ModelInfoCardProps>(
  ({ providerId, model, providerType, apiUrl, apiKey, discoveryTimeoutSeconds, onClose }) => {
  const t = useTranslations('settings.modelService.modelInfo');
  const getUserModelOverride = useProviderStore((state) => state.getUserModelOverride);
  const getDiscoveredModelInfo = useProviderStore((state) => state.getDiscoveredModelInfo);
  const setModelInfo = useProviderStore((state) => state.setModelInfo);
  const mergeDiscoveredModelInfo = useProviderStore((state) => state.mergeDiscoveredModelInfo);

  const savedOverride = getUserModelOverride(providerId, model);
  const discoveredInfo = getDiscoveredModelInfo(providerId, model, apiUrl);

  const [userOverrides, setUserOverrides] = useState<Partial<CustomModelInfo>>(() => savedOverride ?? {});
  const [hasChanges, setHasChanges] = useState(false);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [catalogPreview, setCatalogPreview] = useState<CustomModelInfo | null>(null);
  const [modelsDevModel, setModelsDevModel] = useState<ModelsDevModel | null>(null);

  useEffect(() => {
    setUserOverrides(savedOverride ?? {});
    setHasChanges(false);
  }, [savedOverride]);

  // 共用与 ModelImportDialog 同一套端点发现 + models.dev 合并函数：实报观测写入 discoveredModelInfo，不污染用户覆盖
  useEffect(() => {
    let cancelled = false;
    setIsRefreshing(true);
    getModelsForProvider(providerId, {
      providerType,
      apiUrl,
      apiKey,
      probeModels: [model],
      timeoutSeconds: discoveryTimeoutSeconds,
    })
      .then(({ models, discoveredByModel }) => {
        if (cancelled) {
          return;
        }
        const observed = discoveredByModel?.[model];
        if (observed) {
          mergeDiscoveredModelInfo({ [model]: observed });
        }
        const found = models.find((m) => m.id === model || m.name === model);
        if (found) {
          setModelsDevModel(found);
          setCatalogPreview(mapToCustomModelInfo(found));
        }
      })
      .catch(() => {
        // 静默失败，保留本地覆盖与既有观测
      })
      .finally(() => {
        if (!cancelled) {
          setIsRefreshing(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [providerId, providerType, apiUrl, apiKey, discoveryTimeoutSeconds, model, mergeDiscoveredModelInfo]);

  const effectiveDisplay = useMemo<Partial<CustomModelInfo>>(() => {
    const discoveredWindow = discoveredInfo?.max_input_tokens ?? discoveredInfo?.total_context_tokens;
    return {
      max_input_tokens:
        userOverrides.max_input_tokens ?? discoveredWindow ?? catalogPreview?.max_input_tokens,
      max_output_tokens:
        userOverrides.max_output_tokens ?? discoveredInfo?.max_output_tokens ?? catalogPreview?.max_output_tokens,
      input_cost_per_million:
        userOverrides.input_cost_per_million ?? catalogPreview?.input_cost_per_million,
      output_cost_per_million:
        userOverrides.output_cost_per_million ?? catalogPreview?.output_cost_per_million,
      supports_vision:
        userOverrides.supports_vision ?? discoveredInfo?.supports_vision ?? catalogPreview?.supports_vision,
      supports_function_calling:
        userOverrides.supports_function_calling ??
        discoveredInfo?.supports_function_calling ??
        catalogPreview?.supports_function_calling,
      supports_reasoning:
        userOverrides.supports_reasoning ?? discoveredInfo?.supports_reasoning ?? catalogPreview?.supports_reasoning,
      supports_audio_input:
        userOverrides.supports_audio_input ??
        discoveredInfo?.supports_audio_input ??
        catalogPreview?.supports_audio_input,
      supports_video_input:
        userOverrides.supports_video_input ??
        discoveredInfo?.supports_video_input ??
        catalogPreview?.supports_video_input,
      temperature: userOverrides.temperature,
      extraParams: userOverrides.extraParams,
    };
  }, [userOverrides, discoveredInfo, catalogPreview]);

  // 仅保存用户明确修改过的字段；若全部清空，删除覆盖记录以自动恢复下层观测/目录值
  const handleSave = useCallback(() => {
    const cleaned = sanitizeUserOverrideRecord({
      ...userOverrides,
      source: 'user',
      lastUpdated: new Date().toISOString(),
    });
    setModelInfo(providerId, model, cleaned);
    setHasChanges(false);
    toast({
      title: t('saveSuccess'),
      variant: 'default',
    });
    onClose?.();
  }, [userOverrides, providerId, model, setModelInfo, t, onClose]);

  const updateExtraParams = useCallback((value: Record<string, unknown> | undefined) => {
    setUserOverrides((prev) => ({
      ...prev,
      source: 'user',
      extraParams: value,
    }));
    setHasChanges(true);
  }, []);

  const updateField = useCallback((field: keyof CustomModelInfo, value: string) => {
    const isNumeric = field.includes('million') || field.includes('token');
    let parsed: string | number | undefined;
    if (value === '') {
      parsed = undefined;
    } else if (isNumeric) {
      const n = Number(value);
      parsed = Number.isNaN(n) || n < 0 ? undefined : n;
    } else {
      parsed = value;
    }
    setUserOverrides((prev) => ({ ...prev, source: 'user', [field]: parsed }));
    setHasChanges(true);
  }, []);

  const toggleCapability = useCallback(
    (
      field:
        | 'supports_vision'
        | 'supports_function_calling'
        | 'supports_reasoning'
        | 'supports_audio_input'
        | 'supports_video_input',
    ) => {
      const currentValue = Boolean(effectiveDisplay[field]);
      setUserOverrides((prev) => ({
        ...prev,
        source: 'user',
        [field]: !currentValue,
      }));
      setHasChanges(true);
    },
    [effectiveDisplay],
  );

  const discoveredHardCap = useMemo(() => {
    if (!discoveredInfo?.is_hard_limit) {
      return undefined;
    }
    return discoveredInfo.max_input_tokens ?? discoveredInfo.total_context_tokens;
  }, [discoveredInfo]);

  const exceedsHardCap =
    discoveredHardCap !== undefined &&
    userOverrides.max_input_tokens !== undefined &&
    userOverrides.max_input_tokens > discoveredHardCap;

  const hasAnyKnownInfo = Boolean(savedOverride || discoveredInfo || modelsDevModel);

  return (
    <div className="space-y-4">
      <div className="flex justify-end">
        <button
          onClick={handleSave}
          disabled={!hasChanges}
          className={cn(
            'flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-sm transition-colors',
            hasChanges
              ? 'bg-primary text-primary-foreground hover:bg-primary/90'
              : 'bg-muted text-muted-foreground cursor-not-allowed',
          )}
        >
          <Save className="w-3.5 h-3.5" />
          {t('save')}
        </button>
      </div>

      <div className="space-y-2">
        <span className="text-sm font-medium text-foreground mb-2 block">{t('capabilities')}</span>
        <div className="flex items-center gap-2 flex-wrap">
          <button onClick={() => toggleCapability('supports_vision')}>
            <CapabilityIcon
              enabled={effectiveDisplay.supports_vision}
              icon={<Eye className="w-4 h-4" />}
              label={t('vision')}
            />
          </button>
          <button onClick={() => toggleCapability('supports_function_calling')}>
            <CapabilityIcon
              enabled={effectiveDisplay.supports_function_calling}
              icon={<Wrench className="w-4 h-4" />}
              label={t('functionCalling')}
            />
          </button>
          <button onClick={() => toggleCapability('supports_audio_input')}>
            <CapabilityIcon
              enabled={effectiveDisplay.supports_audio_input}
              icon={<Headphones className="w-4 h-4" />}
              label={t('audioInput')}
            />
          </button>
          <button onClick={() => toggleCapability('supports_video_input')}>
            <CapabilityIcon
              enabled={effectiveDisplay.supports_video_input}
              icon={<Video className="w-4 h-4" />}
              label={t('videoInput')}
            />
          </button>
          <button onClick={() => toggleCapability('supports_reasoning')}>
            <CapabilityIcon
              enabled={effectiveDisplay.supports_reasoning}
              icon={<Brain className="w-4 h-4" />}
              label={t('reasoning')}
            />
          </button>
        </div>
      </div>

      <div className="bg-muted/30 rounded-lg p-3 space-y-1">
        <EditableField
          label={t('maxContextTokens')}
          value={userOverrides.max_input_tokens}
          type="number"
          placeholder={
            effectiveDisplay.max_input_tokens !== undefined ? String(effectiveDisplay.max_input_tokens) : '128000'
          }
          tooltip={t('contextTokensHint')}
          onChange={(v) => updateField('max_input_tokens', v)}
        />
        {effectiveDisplay.max_input_tokens === undefined && !isRefreshing && (
          <p className="text-[11px] text-amber-700 dark:text-amber-400 pt-1">{t('defaultContextFallbackHint')}</p>
        )}
        {exceedsHardCap && discoveredHardCap !== undefined && (
          <p className="text-[11px] text-amber-700 dark:text-amber-400 pt-1">
            {t('contextExceedsHardLimitHint', { limit: discoveredHardCap })}
          </p>
        )}
        <EditableField
          label={t('maxOutputTokens')}
          value={userOverrides.max_output_tokens}
          type="number"
          placeholder={
            effectiveDisplay.max_output_tokens !== undefined ? String(effectiveDisplay.max_output_tokens) : ''
          }
          tooltip={t('maxOutputTokensHint')}
          onChange={(v) => updateField('max_output_tokens', v)}
        />
      </div>

      <div className="bg-muted/30 rounded-lg p-3 space-y-1">
        <div className="flex items-center gap-1.5 mb-2">
          <BarChart3 className="w-3.5 h-3.5 text-muted-foreground" />
          <span className="text-sm font-medium text-foreground">{t('pricing')}</span>
          <TooltipProvider>
            <Tooltip>
              <TooltipTrigger asChild>
                <HelpCircle className="w-3.5 h-3.5 text-muted-foreground/50 cursor-help" />
              </TooltipTrigger>
              <TooltipContent>
                <span>{t('pricingHint')}</span>
              </TooltipContent>
            </Tooltip>
          </TooltipProvider>
        </div>
        <EditableField
          label={t('inputCostPerToken')}
          value={userOverrides.input_cost_per_million}
          type="number"
          placeholder={
            effectiveDisplay.input_cost_per_million !== undefined
              ? String(effectiveDisplay.input_cost_per_million)
              : '2.50'
          }
          onChange={(v) => updateField('input_cost_per_million', v)}
        />
        <EditableField
          label={t('outputCostPerToken')}
          value={userOverrides.output_cost_per_million}
          type="number"
          placeholder={
            effectiveDisplay.output_cost_per_million !== undefined
              ? String(effectiveDisplay.output_cost_per_million)
              : '10.00'
          }
          onChange={(v) => updateField('output_cost_per_million', v)}
        />
      </div>

      <div className="bg-muted/30 rounded-lg p-3">
        <TemperatureSlider
          value={userOverrides.temperature ?? 0.7}
          onChange={(v) => {
            setUserOverrides((prev) => ({ ...prev, source: 'user', temperature: v }));
            setHasChanges(true);
          }}
        />
      </div>

      <JsonEditor
        value={userOverrides.extraParams || {}}
        onChange={(val) => updateExtraParams(Object.keys(val).length > 0 ? val : undefined)}
        label={t('extraParams')}
        helpText={t('extraParamsHint')}
        placeholder={'{\n  "reasoning_effort": "high"\n}'}
      />

      {!hasAnyKnownInfo && !isRefreshing && (
        <div className="flex items-start gap-2 p-3 bg-amber-50 dark:bg-amber-900/20 rounded-lg text-amber-700 dark:text-amber-400">
          <HelpCircle className="w-4 h-4 mt-0.5 flex-shrink-0" />
          <p className="text-xs">{t('noInfoHint')}</p>
        </div>
      )}
    </div>
  );
});
ModelInfoCard.displayName = 'ModelInfoCard';

export const ModelInfoDialog = memo<{
  open: boolean;
  onOpenChange: (open: boolean) => void;
  providerId: string;
  model: string;
  providerType?: CustomProviderType;
  apiUrl?: string;
  apiKey?: string;
  discoveryTimeoutSeconds?: number;
}>(({ open, onOpenChange, providerId, model, providerType, apiUrl, apiKey, discoveryTimeoutSeconds }) => {
  const t = useTranslations('settings.modelService.modelInfo');

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <span>{t('title')}</span>
            <span className="text-sm font-normal text-muted-foreground">{model}</span>
          </DialogTitle>
        </DialogHeader>
        <ModelInfoCard
          providerId={providerId}
          model={model}
          providerType={providerType}
          apiUrl={apiUrl}
          apiKey={apiKey}
          discoveryTimeoutSeconds={discoveryTimeoutSeconds}
          onClose={() => onOpenChange(false)}
        />
      </DialogContent>
    </Dialog>
  );
});
ModelInfoDialog.displayName = 'ModelInfoDialog';

export default ModelInfoCard;
