import { useState, useCallback } from 'react';
import { IconChevronDown, IconChevronRight, IconCopy, IconShield } from '@/components/features/icons/PremiumIcons';
import { useTranslations } from 'next-intl';
import { writeToClipboard } from '@/lib/utils/clipboardUtils';
import { InputField } from '../FormFields';
import { MCPServiceConfig, MCPOAuthSettings } from '@/store/useConfigStore';
import { getMcpOAuthRedirectUri } from './mcpOAuthRedirectUri';

/** OAuth scope 是以空格分隔的协议记号，示例不随界面语言变化。 */
const SCOPE_EXAMPLE = 'read write';

/** 用户在服务商处登记 OAuth 应用时要填的回调地址；与授权请求发出的 `redirect_uri` 同源同值。 */
function RedirectUriField() {
  const t = useTranslations('settings');
  const redirectUri = getMcpOAuthRedirectUri();

  return (
    <div className="flex flex-col space-y-1">
      <span className="text-black/70 dark:text-white/70 text-sm">{t('mcpOAuthRedirectUri')}</span>
      <div className="flex items-center gap-2">
        <code className="flex-1 min-w-0 truncate px-3 py-2 border border-border rounded-lg bg-muted/30 text-xs font-mono select-all">
          {redirectUri}
        </code>
        <button
          type="button"
          onClick={() => void writeToClipboard(redirectUri)}
          aria-label={t('mcpOAuthRedirectUriCopy')}
          title={t('mcpOAuthRedirectUriCopy')}
          className="p-2 rounded-lg text-muted-foreground hover:bg-muted hover:text-foreground transition-colors shrink-0"
        >
          <IconCopy className="w-3.5 h-3.5" />
        </button>
      </div>
      <p className="text-xs text-muted-foreground">{t('mcpOAuthRedirectUriHint')}</p>
    </div>
  );
}

export function MCPOAuthSection({
  formData,
  onFormDataChange,
}: {
  formData: MCPServiceConfig;
  onFormDataChange: (data: MCPServiceConfig) => void;
}) {
  const t = useTranslations('settings');
  const oauth = formData.oauth;
  const hasOAuth = !!oauth?.clientId;
  const [expanded, setExpanded] = useState(hasOAuth);

  const updateOAuth = useCallback(
    (updates: Partial<MCPOAuthSettings>) => {
      const current: MCPOAuthSettings = oauth || {
        authorizationEndpoint: '',
        tokenEndpoint: '',
        clientId: '',
      };
      onFormDataChange({ ...formData, oauth: { ...current, ...updates } });
    },
    [formData, oauth, onFormDataChange],
  );

  const clearOAuth = useCallback(() => {
    onFormDataChange({ ...formData, oauth: null });
  }, [formData, onFormDataChange]);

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
        <IconShield className="w-3.5 h-3.5 text-muted-foreground" />
        <span>OAuth 2.0</span>
        {hasOAuth && <span className="ml-auto text-xs text-primary font-normal">{t('mcpOAuthConfigured')}</span>}
      </button>
      {expanded && (
        <div className="p-3 pt-0 space-y-3">
          <RedirectUriField />
          <InputField
            label={t('mcpOAuthClientId')}
            value={oauth?.clientId || ''}
            onChange={(e) => updateOAuth({ clientId: e.target.value })}
            placeholder="your-app-client-id"
          />
          <InputField
            label={t('mcpOAuthClientSecret')}
            isPassword
            value={oauth?.clientSecret || ''}
            onChange={(e) => updateOAuth({ clientSecret: e.target.value || undefined })}
            placeholder={t('mcpOAuthClientSecretPlaceholder')}
          />
          <InputField
            label={t('mcpOAuthAuthEndpoint')}
            value={oauth?.authorizationEndpoint || ''}
            onChange={(e) => updateOAuth({ authorizationEndpoint: e.target.value })}
            placeholder="https://provider.com/oauth/authorize"
          />
          <InputField
            label={t('mcpOAuthTokenEndpoint')}
            value={oauth?.tokenEndpoint || ''}
            onChange={(e) => updateOAuth({ tokenEndpoint: e.target.value })}
            placeholder="https://provider.com/oauth/token"
          />
          <InputField
            label={t('mcpOAuthScope')}
            value={oauth?.scope || ''}
            onChange={(e) => updateOAuth({ scope: e.target.value || undefined })}
            placeholder={SCOPE_EXAMPLE}
          />
          {hasOAuth && (
            <button
              type="button"
              onClick={clearOAuth}
              className="text-xs text-red-500 hover:text-red-600 transition-colors"
            >
              {t('mcpOAuthClear')}
            </button>
          )}
          <p className="text-xs text-muted-foreground">{t('mcpOAuthHint')}</p>
        </div>
      )}
    </div>
  );
}
