'use client';

import { memo, useCallback } from 'react';
import { useTranslations } from 'use-intl';
import { Clock } from 'lucide-react';
import {
  DEFAULT_DISCOVERY_TIMEOUT_SECONDS,
  MAX_DISCOVERY_TIMEOUT_SECONDS,
  MIN_DISCOVERY_TIMEOUT_SECONDS,
} from '@/services/llm-discovery-api';

interface DiscoveryTimeoutConfigProps {
  value?: number;
  onChange: (value: number | undefined) => void;
}

export const DiscoveryTimeoutConfig = memo<DiscoveryTimeoutConfigProps>(({ value, onChange }) => {
  const t = useTranslations('settings.modelService');

  const handleChange = useCallback(
    (e: React.ChangeEvent<HTMLInputElement>) => {
      const raw = e.target.value.trim();
      if (!raw) {
        onChange(undefined);
        return;
      }
      const parsed = Number(raw);
      if (Number.isFinite(parsed) && parsed > 0) {
        onChange(parsed);
      }
    },
    [onChange],
  );

  const handleBlur = useCallback(() => {
    if (value === undefined) {
      return;
    }
    const clamped = Math.min(Math.max(value, MIN_DISCOVERY_TIMEOUT_SECONDS), MAX_DISCOVERY_TIMEOUT_SECONDS);
    if (clamped !== value) {
      onChange(clamped);
    }
  }, [value, onChange]);

  return (
    <div className="space-y-2 pt-1" data-testid="discovery-timeout-config-section">
      <div className="flex items-center justify-between gap-4">
        <div className="flex items-center gap-2 min-w-0">
          <Clock className="w-4 h-4 text-muted-foreground shrink-0" />
          <label
            htmlFor="provider-discovery-timeout"
            className="text-sm font-semibold text-foreground uppercase tracking-wide"
          >
            {t('discoveryTimeout')}
          </label>
        </div>
        <div className="flex items-center gap-1.5 shrink-0">
          <input
            id="provider-discovery-timeout"
            type="number"
            min={MIN_DISCOVERY_TIMEOUT_SECONDS}
            max={MAX_DISCOVERY_TIMEOUT_SECONDS}
            step={1}
            value={value ?? ''}
            onChange={handleChange}
            onBlur={handleBlur}
            placeholder={String(DEFAULT_DISCOVERY_TIMEOUT_SECONDS)}
            className="w-20 px-2.5 py-1.5 text-sm text-right bg-background border border-border/60 rounded-lg focus:outline-none focus:border-primary/50 focus:ring-1 focus:ring-primary/20"
          />
          <span className="text-xs text-muted-foreground">{t('discoveryTimeoutUnit')}</span>
        </div>
      </div>
      <p className="text-xs text-muted-foreground/80 leading-relaxed">{t('discoveryTimeoutDescription')}</p>
    </div>
  );
});

DiscoveryTimeoutConfig.displayName = 'DiscoveryTimeoutConfig';
export default DiscoveryTimeoutConfig;
