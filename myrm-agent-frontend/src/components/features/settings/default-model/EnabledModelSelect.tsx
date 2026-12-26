'use client';

import { memo, useState, useMemo, useEffect } from 'react';
import { useTranslations } from 'next-intl';
import { IconChevronDown, IconSearch } from '@/components/features/icons/PremiumIcons';
import { cn } from '@/lib/utils/classnameUtils';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/primitives/popover';
import { ProviderConfig, SingleModelSelection } from '@/store/config/providerTypes';
import ProviderIcon from '../model-service/ProviderIcon';
import CapabilityIcons from '@/components/features/app-shell/capability-icons';
import OpenCodeContributorNotice from '../model-service/OpenCodeContributorNotice';
import { shouldShowContributorNotice } from '../model-service/opencode-contributor-utils';
import { fetchModelCapabilitiesBatch, type ModelCapabilities } from '@/services/llm-config';
import {
  collectLocalCapabilities,
  makeModelKey,
  mergeFetchedCapabilities,
} from '@/components/features/app-shell/model-picker-catalog';
import useProviderStore from '@/store/useProviderStore';

export interface EnabledModel {
  providerId: string;
  providerName: string;
  model: string;
}

interface EnabledModelSelectProps {
  /** Omit when the caller renders its own label above the trigger. */
  label?: string;
  value: SingleModelSelection | null;
  onChange: (selection: SingleModelSelection | null) => void;
  enabledModels: EnabledModel[];
  providers: ProviderConfig[];
  placeholder?: string;
  isModelRestricted?: (modelName: string) => boolean;
}

const EnabledModelSelect = memo<EnabledModelSelectProps>(
  ({ label, value, onChange, enabledModels, providers, placeholder, isModelRestricted }) => {
    const t = useTranslations('settings.defaultModel');
    const [open, setOpen] = useState(false);
    const [search, setSearch] = useState('');
    const [modelCapabilities, setModelCapabilities] = useState<Record<string, ModelCapabilities>>({});
    const customModelInfo = useProviderStore((state) => state.customModelInfo);
    const discoveredModelInfo = useProviderStore((state) => state.discoveredModelInfo);

    // 当弹窗打开时，按完整 providerId/rawModel 键合并本地覆盖、端点观测与服务端能力补全
    useEffect(() => {
      if (!open || enabledModels.length === 0) {
        return;
      }
      let cancelled = false;
      const { mapped, costs, toFetch, localByKey } = collectLocalCapabilities(
        enabledModels,
        providers,
        customModelInfo,
        discoveredModelInfo,
      );

      if (toFetch.length > 0) {
        Promise.resolve(fetchModelCapabilitiesBatch(toFetch)).then((capabilities) => {
          if (cancelled) {
            return;
          }
          if (capabilities) {
            mergeFetchedCapabilities(capabilities, toFetch, mapped, costs, localByKey);
          }
          setModelCapabilities({ ...mapped });
        });
      } else {
        setModelCapabilities(mapped);
      }
      return () => {
        cancelled = true;
      };
    }, [open, enabledModels, providers, customModelInfo, discoveredModelInfo]);

    // 按提供商分组
    const modelsByProvider = useMemo(() => {
      const grouped: Record<string, { provider: ProviderConfig; models: string[] }> = {};

      for (const em of enabledModels) {
        const modelLower = em.model.toLowerCase();
        if (search && !modelLower.includes(search.toLowerCase())) {
          continue;
        }

        if (!grouped[em.providerId]) {
          const provider = providers.find((p) => p.id === em.providerId);
          if (!provider) {
            continue;
          }
          grouped[em.providerId] = { provider, models: [] };
        }
        grouped[em.providerId].models.push(em.model);
      }

      return Object.values(grouped);
    }, [enabledModels, providers, search]);

    const selectedProvider = value ? providers.find((p) => p.id === value.providerId) : null;
    const displayValue = value
      ? `${selectedProvider?.name || value.providerId} / ${value.model}`
      : placeholder || t('autoFollowMain');

    const handleSelect = (providerId: string, model: string) => {
      onChange({ providerId, model });
      setOpen(false);
      setSearch('');
    };

    const handleSelectAuto = () => {
      onChange(null);
      setOpen(false);
      setSearch('');
    };

    const showContributorNotice = shouldShowContributorNotice(value);

    return (
      <div className="space-y-3">
        {label ? <label className="text-sm font-medium text-foreground block">{label}</label> : null}
        <Popover open={open} onOpenChange={setOpen}>
          <PopoverTrigger asChild>
            <button
              type="button"
              className={cn(
                'flex items-center justify-between w-full px-3 py-2.5 text-sm rounded-lg border transition-colors cursor-pointer',
                'bg-secondary/50 border-border hover:border-primary/50',
                !value && 'text-muted-foreground',
              )}
            >
              <div className="flex items-center gap-2 truncate">
                {value?.providerId && <ProviderIcon providerId={value.providerId} size={16} />}
                <span className="truncate">{displayValue}</span>
              </div>
              <IconChevronDown className="w-4 h-4 flex-shrink-0 ml-2" />
            </button>
          </PopoverTrigger>
          <PopoverContent className="w-80 p-0" align="start">
            {/* 搜索框 */}
            <div className="p-2 border-b border-border">
              <div className="relative">
                <IconSearch className="w-3.5 h-3.5 absolute left-2.5 top-1/2 -translate-y-1/2 text-muted-foreground" />
                <input
                  type="text"
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder={t('searchModels')}
                  className="w-full pl-8 pr-3 py-2 text-sm bg-secondary/50 border-none rounded-lg focus:outline-none"
                />
              </div>
            </div>

            {/* 模型列表 */}
            <div className="max-h-64 overflow-y-auto">
              {/* Auto (Follow Main Model) option */}
              <button
                type="button"
                onClick={handleSelectAuto}
                className={cn(
                  'flex items-center w-full px-3 py-2.5 text-sm hover:bg-accent transition-colors cursor-pointer gap-2 border-b border-border/50',
                  !value && 'bg-primary/10 text-primary',
                )}
              >
                <IconChevronDown className="w-3.5 h-3.5 text-muted-foreground rotate-90" />
                <span className="truncate flex-1 text-left font-medium">{t('autoFollowMain')}</span>
                {!value && <span className="text-xs text-primary">✓</span>}
              </button>

              {modelsByProvider.length === 0 ? (
                <div className="p-4 text-center text-sm text-muted-foreground">{t('noEnabledModels')}</div>
              ) : (
                modelsByProvider.map(({ provider, models }) => (
                  <div key={provider.id}>
                    {/* 提供商分组标题 */}
                    <div className="flex items-center gap-2 px-3 py-2 text-xs font-semibold text-muted-foreground bg-secondary/50 sticky top-0 border-b border-border/50">
                      <ProviderIcon providerId={provider.id} size={14} />
                      <span>{provider.name}</span>
                      <span className="ml-auto text-muted-foreground/60">{models.length}</span>
                    </div>
                    {/* 模型列表（缩进显示） */}
                    {models.map((model) => {
                      const isSelected = value?.providerId === provider.id && value?.model === model;
                      const capabilities = modelCapabilities[makeModelKey(provider.id, model)];
                      const restricted = isModelRestricted?.(model) ?? false;
                      return (
                        <button
                          key={`${provider.id}-${model}`}
                          type="button"
                          onClick={() => !restricted && handleSelect(provider.id, model)}
                          disabled={restricted}
                          className={cn(
                            'flex items-center w-full pl-9 pr-3 py-2.5 text-sm transition-colors gap-2',
                            restricted ? 'opacity-40 cursor-not-allowed' : 'hover:bg-accent cursor-pointer',
                            isSelected && !restricted && 'bg-primary/10 text-primary',
                          )}
                          title={
                            restricted
                              ? t('modelRestricted', { default: 'Restricted by organization policy' })
                              : undefined
                          }
                        >
                          <span className="truncate flex-1 text-left">{model}</span>
                          {capabilities && <CapabilityIcons capabilities={capabilities} />}
                          {restricted && <span className="text-xs text-destructive-text font-medium">×</span>}
                        </button>
                      );
                    })}
                  </div>
                ))
              )}
            </div>
          </PopoverContent>
        </Popover>
        {showContributorNotice && <OpenCodeContributorNotice variant="model" />}
      </div>
    );
  },
);

EnabledModelSelect.displayName = 'EnabledModelSelect';

export default EnabledModelSelect;
