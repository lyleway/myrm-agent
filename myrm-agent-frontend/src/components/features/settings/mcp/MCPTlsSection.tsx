import { useState } from 'react';
import { IconChevronDown, IconChevronRight, IconLock } from '@/components/features/icons/PremiumIcons';
import { useTranslations } from 'next-intl';
import { InputField } from '../FormFields';
import { MCPServiceConfig } from '@/store/useConfigStore';

export function MCPTlsSection({
  formData,
  onFormDataChange,
}: {
  formData: MCPServiceConfig;
  onFormDataChange: (data: MCPServiceConfig) => void;
}) {
  const t = useTranslations('settings');
  const hasTlsValues =
    !!(formData.sslVerify !== undefined && formData.sslVerify !== null) ||
    !!formData.clientCert ||
    !!formData.clientKey ||
    !!formData.clientKeyPassword;
  const [expanded, setExpanded] = useState(hasTlsValues);

  const sslVerifyDisplay = (() => {
    if (formData.sslVerify === false) {
      return 'false';
    }
    if (typeof formData.sslVerify === 'string') {
      return formData.sslVerify;
    }
    return '';
  })();

  const handleSslVerifyChange = (value: string) => {
    const trimmed = value.trim();
    if (trimmed === '' || trimmed === 'true') {
      onFormDataChange({ ...formData, sslVerify: null });
    } else if (trimmed === 'false') {
      onFormDataChange({ ...formData, sslVerify: false });
    } else {
      onFormDataChange({ ...formData, sslVerify: trimmed });
    }
  };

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
        <IconLock className="w-3.5 h-3.5 text-muted-foreground" />
        <span>{t('mcpTlsSection')}</span>
        {hasTlsValues && <span className="ml-auto text-xs text-primary font-normal">{t('mcpTlsConfigured')}</span>}
      </button>
      {expanded && (
        <div className="p-3 pt-0 space-y-3">
          <InputField
            label={t('mcpSslVerify')}
            value={sslVerifyDisplay}
            onChange={(e) => handleSslVerifyChange(e.target.value)}
            placeholder={t('mcpSslVerifyPlaceholder')}
          />
          {formData.sslVerify === false && (
            <div className="flex items-start gap-2 p-2.5 rounded-lg bg-amber-50 dark:bg-amber-950/30 border border-amber-200 dark:border-amber-800/50">
              <IconLock className="w-3.5 h-3.5 text-amber-600 dark:text-amber-400 mt-0.5 shrink-0" />
              <p className="text-xs text-amber-700 dark:text-amber-300">{t('mcpSslVerifyWarning')}</p>
            </div>
          )}
          <InputField
            label={t('mcpClientCert')}
            value={formData.clientCert || ''}
            onChange={(e) => onFormDataChange({ ...formData, clientCert: e.target.value || null })}
            placeholder={t('mcpClientCertPlaceholder')}
          />
          <InputField
            label={t('mcpClientKey')}
            value={formData.clientKey || ''}
            onChange={(e) => onFormDataChange({ ...formData, clientKey: e.target.value || null })}
            placeholder={t('mcpClientKeyPlaceholder')}
          />
          <InputField
            label={t('mcpClientKeyPassword')}
            isPassword
            value={formData.clientKeyPassword || ''}
            onChange={(e) => onFormDataChange({ ...formData, clientKeyPassword: e.target.value || null })}
            placeholder={t('mcpClientKeyPasswordPlaceholder')}
          />
          <p className="text-xs text-muted-foreground">{t('mcpTlsHint')}</p>
        </div>
      )}
    </div>
  );
}
