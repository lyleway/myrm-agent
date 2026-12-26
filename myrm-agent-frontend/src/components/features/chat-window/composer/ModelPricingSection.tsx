'use client';

/**
 * [INPUT]
 * - @/services/pricing::fetchModelPricing, ModelPricingItem (POS: 模型四维单价 API)
 * - next-intl chat.modelPricing.* (POS: 单价表文案)
 *
 * [OUTPUT]
 * - ModelPricingSection: 纯内联模型单价矩阵组件（无 Popover 嵌套），仅在激活时按需拉取
 *
 * [POS]
 * 供 TelemetryPopoverContent 第二个页签内联渲染，彻底消除原先 Popover 套 Popover 的焦点与 Esc 冲突。
 */

import { useEffect, useState } from 'react';
import { useTranslations } from 'next-intl';
import { Coins, HelpCircle, Zap } from 'lucide-react';
import { fetchModelPricing, type ModelPricingItem } from '@/services/pricing';

interface ModelPricingSectionProps {
  currentModel: string;
  active: boolean;
}

export function ModelPricingSection({ currentModel, active }: ModelPricingSectionProps) {
  const t = useTranslations('chat.modelPricing');
  const [pricingState, setPricingState] = useState<{
    model: string;
    map: Record<string, ModelPricingItem>;
  } | null>(null);

  useEffect(() => {
    if (!active) {
      return;
    }
    let mounted = true;

    fetchModelPricing(currentModel)
      .then((res) => {
        if (mounted) {
          setPricingState({ model: currentModel, map: res.models });
        }
      })
      .catch(() => {
        if (mounted) {
          setPricingState({ model: currentModel, map: {} });
        }
      });

    return () => {
      mounted = false;
    };
  }, [active, currentModel]);

  const loading = active && pricingState?.model !== currentModel;
  const pricingMap = pricingState?.model === currentModel ? pricingState.map : {};
  const activeItem = pricingMap[currentModel];
  const otherItems = Object.values(pricingMap).filter((item) => item.model !== currentModel);

  return (
    <div className="space-y-3 text-xs">
      <div className="flex items-center justify-between border-b border-border/60 pb-2">
        <div className="flex items-center gap-1.5 font-semibold text-foreground">
          <Coins className="h-3.5 w-3.5 text-amber-500" />
          <span>{t('title')}</span>
        </div>
        <span className="rounded bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">{t('sourceBadge')}</span>
      </div>

      {loading ? (
        <div className="py-6 text-center text-muted-foreground animate-pulse">{t('loading')}</div>
      ) : (
        <>
          {activeItem && (
            <div className="space-y-2 rounded-lg border border-primary/20 bg-primary/5 p-2.5">
              <div className="flex items-center justify-between gap-2">
                <span className="max-w-[200px] truncate text-xs font-medium text-foreground">{activeItem.model}</span>
                {activeItem.supports_prompt_caching && (
                  <span className="flex shrink-0 items-center gap-0.5 rounded-full bg-emerald-500/10 px-1.5 py-0.5 text-[10px] font-medium text-emerald-600 dark:text-emerald-400">
                    <Zap className="h-2.5 w-2.5 fill-current" />
                    {t('supportsCache')}
                  </span>
                )}
              </div>
              <div className="grid grid-cols-2 gap-2 text-[11px]">
                <div className="rounded border border-border/40 bg-background p-1.5">
                  <div className="text-[10px] text-muted-foreground">{t('inputPrice')}</div>
                  <div className="font-semibold tabular-nums text-foreground">
                    ${activeItem.input_cost_per_mtoken.toFixed(2)} / 1M
                  </div>
                </div>
                <div className="rounded border border-border/40 bg-background p-1.5">
                  <div className="text-[10px] text-muted-foreground">{t('outputPrice')}</div>
                  <div className="font-semibold tabular-nums text-foreground">
                    ${activeItem.output_cost_per_mtoken.toFixed(2)} / 1M
                  </div>
                </div>
                {activeItem.cache_read_cost_per_mtoken !== null && (
                  <div className="col-span-2 flex items-center justify-between rounded border border-emerald-500/20 bg-emerald-500/5 p-1.5">
                    <div>
                      <div className="flex items-center gap-1 text-[10px] text-emerald-700 dark:text-emerald-300">
                        <Zap className="h-2.5 w-2.5 fill-current" />
                        {t('cacheReadPrice')}
                      </div>
                      <div className="font-bold tabular-nums text-emerald-600 dark:text-emerald-400">
                        ${activeItem.cache_read_cost_per_mtoken.toFixed(2)} / 1M
                      </div>
                    </div>
                    {activeItem.cache_read_discount !== null && (
                      <div className="text-right">
                        <span className="text-[10px] text-emerald-700 dark:text-emerald-300">{t('savings')}</span>
                        <div className="text-sm font-extrabold tabular-nums text-emerald-600 dark:text-emerald-400">
                          {(activeItem.cache_read_discount * 100).toFixed(0)}%
                        </div>
                      </div>
                    )}
                  </div>
                )}
              </div>
            </div>
          )}

          {otherItems.length > 0 && (
            <div className="space-y-1.5">
              <div className="text-[11px] font-medium text-muted-foreground">{t('compareTitle')}</div>
              <div className="max-h-40 space-y-1 overflow-y-auto pr-1 text-[10px]">
                {otherItems.slice(0, 6).map((item) => (
                  <div
                    key={item.model}
                    className="flex items-center justify-between rounded bg-muted/40 p-1.5 transition-colors hover:bg-muted/70"
                  >
                    <span className="max-w-[140px] truncate font-mono text-foreground">{item.model}</span>
                    <div className="flex items-center gap-2 tabular-nums">
                      <span className="text-muted-foreground">
                        {t('inPrice', { price: `$${item.input_cost_per_mtoken.toFixed(2)}` })}
                      </span>
                      <span className="text-muted-foreground">
                        {t('outPrice', { price: `$${item.output_cost_per_mtoken.toFixed(2)}` })}
                      </span>
                      {item.cache_read_discount !== null && (
                        <span className="font-medium text-emerald-600 dark:text-emerald-400">
                          -{(item.cache_read_discount * 100).toFixed(0)}%
                        </span>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          <div className="flex items-center gap-1 border-t border-border/50 pt-1.5 text-[10px] text-muted-foreground">
            <HelpCircle className="h-3 w-3 shrink-0" />
            <span>{t('footnote')}</span>
          </div>
        </>
      )}
    </div>
  );
}
