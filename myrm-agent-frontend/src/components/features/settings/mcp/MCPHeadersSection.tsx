import { useState } from 'react';
import {
  IconChevronDown,
  IconChevronRight,
  IconGlobe,
  IconKey,
  IconPlus,
  IconTrash,
} from '@/components/features/icons/PremiumIcons';
import { useTranslations } from 'next-intl';
import { cn } from '@/lib/utils/classnameUtils';
import { MCPServiceConfig } from '@/store/useConfigStore';

export function MCPHeadersSection({
  formData,
  onFormDataChange,
}: {
  formData: MCPServiceConfig;
  onFormDataChange: (data: MCPServiceConfig) => void;
}) {
  const t = useTranslations('settings');
  const headers = formData.headers || {};
  const entries = Object.entries(headers);
  const hasHeaders = entries.length > 0;
  const [expanded, setExpanded] = useState(hasHeaders);

  const updateHeaders = (newHeaders: Record<string, string>) => {
    const cleaned = Object.keys(newHeaders).length > 0 ? newHeaders : null;
    onFormDataChange({ ...formData, headers: cleaned });
  };

  const addHeader = () => {
    let newKey = '';
    let suffix = 1;
    while (newKey in headers) {
      newKey = `Header-${suffix++}`;
    }
    updateHeaders({ ...headers, [newKey]: '' });
    if (!expanded) {
      setExpanded(true);
    }
  };

  const removeHeader = (key: string) => {
    const next = { ...headers };
    delete next[key];
    updateHeaders(next);
  };

  const renameKey = (oldKey: string, newKey: string, idx: number) => {
    const rebuilt: Record<string, string> = {};
    entries.forEach(([k, v], i) => {
      rebuilt[i === idx ? newKey : k] = v;
    });
    updateHeaders(rebuilt);
  };

  const updateValue = (key: string, value: string) => {
    updateHeaders({ ...headers, [key]: value });
  };

  const isSecretRef = (v: string) => /\{\{secret:/.test(v);

  return (
    <div className="border border-border rounded-lg overflow-hidden">
      <button
        type="button"
        onClick={() => setExpanded(!expanded)}
        className="w-full flex items-center gap-2 p-3 text-sm font-medium text-foreground/80 hover:bg-muted/40 transition-colors"
      >
        {expanded ? (
          <IconChevronDown className="w-3.5 h-3.5 text-muted-foreground" />
        ) : (
          <IconChevronRight className="w-3.5 h-3.5 text-muted-foreground" />
        )}
        <IconGlobe className="w-3.5 h-3.5 text-muted-foreground" />
        <span>{t('mcpHeadersSection')}</span>
        {hasHeaders && <span className="ml-auto text-xs text-primary font-normal">{t('mcpHeadersConfigured')}</span>}
      </button>
      {expanded && (
        <div className="p-3 pt-0 space-y-2">
          {entries.map(([key, value], idx) => (
            <div key={idx} className="flex flex-col sm:flex-row items-stretch sm:items-center gap-1.5 sm:gap-2">
              <input
                type="text"
                value={key}
                onChange={(e) => renameKey(key, e.target.value, idx)}
                className={cn(
                  'flex-1 min-w-0 px-2.5 py-1.5 text-sm border border-border rounded-lg',
                  'bg-muted/30 focus:outline-none focus:ring-2 focus:ring-primary/20 focus:border-primary/50',
                )}
                placeholder={t('mcpHeaderKeyPlaceholder')}
              />
              <div className="flex items-center gap-1.5 sm:gap-2 flex-1 min-w-0">
                <div className="relative flex-1 min-w-0">
                  <input
                    type="text"
                    value={value}
                    onChange={(e) => updateValue(key, e.target.value)}
                    className={cn(
                      'w-full px-2.5 py-1.5 text-sm border border-border rounded-lg font-mono',
                      'bg-muted/30 focus:outline-none focus:ring-2 focus:ring-primary/20 focus:border-primary/50',
                      isSecretRef(value) && 'pr-7',
                    )}
                    placeholder={t('mcpHeaderValuePlaceholder')}
                  />
                  {isSecretRef(value) && (
                    <IconKey className="absolute right-2 top-1/2 -translate-y-1/2 w-3.5 h-3.5 text-amber-500" />
                  )}
                </div>
                <button
                  type="button"
                  onClick={() => removeHeader(key)}
                  className="p-1.5 rounded-lg hover:bg-red-50 dark:hover:bg-red-950/30 text-muted-foreground hover:text-red-500 transition-colors shrink-0"
                >
                  <IconTrash className="w-3.5 h-3.5" />
                </button>
              </div>
            </div>
          ))}
          <button
            type="button"
            onClick={addHeader}
            className="flex items-center gap-1.5 text-xs text-primary hover:text-primary/80 transition-colors py-1"
          >
            <IconPlus className="w-3 h-3" />
            <span>{t('mcpHeaderAdd')}</span>
          </button>
          <p className="text-xs text-muted-foreground">{t('mcpHeadersHint')}</p>
        </div>
      )}
    </div>
  );
}
