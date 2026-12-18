import { useState, useCallback, useEffect, useId, memo } from 'react';
import { useTranslations } from 'next-intl';
import { IconLoader, IconShieldCheck, IconAlertTriangle } from '@/components/features/icons/PremiumIcons';
import {
  buildRegistryMcpConfig,
  initialRegistryValues,
  isSecretRegistryInput,
  missingRegistryInputs,
} from '@/lib/utils/mcp-config';
import { getMCPRegistryDetail, type MCPRegistryInput, type MCPRegistryServerDetail } from '@/services/mcpRegistry';
import type { MCPServiceConfig } from '@/store/config/types';

const FIELD_CLASS =
  'w-full rounded-lg border border-border bg-secondary px-3 py-2 text-sm text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-primary/40 font-mono';

interface MCPInstallWizardProps {
  qualifiedName: string;
  onInstall: (config: MCPServiceConfig) => void | Promise<void>;
  onCancel: () => void;
}

interface InputFieldProps {
  input: MCPRegistryInput;
  value: string;
  onChange: (value: string) => void;
}

function InputField({ input, value, onChange }: InputFieldProps) {
  const t = useTranslations('settings');
  const id = useId();
  const stateLabel = input.required ? t('mcpRegistryRequired') : t('mcpRegistryOptional');
  const secret = isSecretRegistryInput(input);

  return (
    <div className="space-y-1">
      <label htmlFor={id} className="flex items-center gap-1 text-xs font-medium text-foreground break-all">
        {input.name}
        {input.required && <span className="text-destructive-text">*</span>}
      </label>
      {input.description && <p className="text-[11px] text-muted-foreground">{input.description}</p>}
      {input.choices.length > 0 ? (
        <select id={id} value={value} onChange={(e) => onChange(e.target.value)} className={FIELD_CLASS}>
          <option value="">{stateLabel}</option>
          {input.choices.map((choice) => (
            <option key={choice} value={choice}>
              {choice}
            </option>
          ))}
        </select>
      ) : (
        <input
          id={id}
          type={secret ? 'password' : 'text'}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          placeholder={stateLabel}
          // 'new-password' keeps the browser from filling the user's saved login into a credential field.
          autoComplete={secret ? 'new-password' : 'off'}
          spellCheck={false}
          className={FIELD_CLASS}
        />
      )}
    </div>
  );
}

/** Keyed by server: a different target starts from a clean form instead of inheriting the previous inputs and error. */
export const MCPInstallWizard = memo(function MCPInstallWizard(props: MCPInstallWizardProps) {
  return <InstallWizardBody key={props.qualifiedName} {...props} />;
});

function InstallWizardBody({ qualifiedName, onInstall, onCancel }: MCPInstallWizardProps) {
  const t = useTranslations('settings');
  const [detail, setDetail] = useState<MCPRegistryServerDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [values, setValues] = useState<Record<string, string>>({});
  const [installing, setInstalling] = useState(false);
  const [iconFailed, setIconFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    getMCPRegistryDetail(qualifiedName)
      .then((d) => {
        if (cancelled) {
          return;
        }
        setDetail(d);
        setValues(initialRegistryValues(d.inputs));
      })
      .catch((e) => {
        if (cancelled) {
          return;
        }
        setError(e instanceof Error ? e.message : t('mcpRegistryLoadFailed'));
      })
      .finally(() => {
        if (!cancelled) {
          setLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [qualifiedName, t]);

  const handleInstall = useCallback(async () => {
    if (!detail) {
      return;
    }

    const missing = missingRegistryInputs(detail.inputs, values);
    if (missing.length > 0) {
      setError(t('mcpRegistryMissingRequired', { fields: missing.map((input) => input.name).join(', ') }));
      return;
    }

    setInstalling(true);
    setError(null);
    try {
      await onInstall(buildRegistryMcpConfig(detail, values));
    } catch (e) {
      setError(e instanceof Error ? e.message : t('mcpRegistryInstallFailed'));
    } finally {
      setInstalling(false);
    }
  }, [detail, values, onInstall, t]);

  if (loading) {
    return (
      <div className="flex flex-col items-center justify-center py-12 text-muted-foreground text-sm">
        <IconLoader className="w-5 h-5 animate-spin mb-2" />
        {t('mcpRegistryLoadingDetail')}
      </div>
    );
  }

  if (error && !detail) {
    return (
      <div className="flex flex-col items-center py-8 space-y-3">
        <div className="rounded-lg border border-destructive/30 bg-destructive/10 px-4 py-3 text-sm text-destructive-text">
          {error}
        </div>
        <button onClick={onCancel} className="text-sm text-primary hover:underline">
          {t('mcpRegistryBackToList')}
        </button>
      </div>
    );
  }

  if (!detail) {
    return null;
  }

  const isStdio = detail.transportType === 'stdio';
  const target = isStdio ? [detail.command, ...detail.args].join(' ') : detail.url;

  return (
    <div className="space-y-5">
      <div className="flex items-center space-x-3">
        {detail.iconUrl && !iconFailed ? (
          // oxlint-disable-next-line next/no-img-element -- publisher-hosted addresses that next/image cannot optimize
          <img
            src={detail.iconUrl}
            alt=""
            referrerPolicy="no-referrer"
            onError={() => setIconFailed(true)}
            className="w-10 h-10 rounded-lg object-contain bg-muted"
          />
        ) : (
          <div className="w-10 h-10 rounded-lg bg-primary/10 flex items-center justify-center">
            <IconShieldCheck className="w-5 h-5 text-primary" />
          </div>
        )}
        <div className="min-w-0">
          <h3 className="text-base font-semibold text-foreground break-words">{detail.displayName}</h3>
          <p className="text-xs text-muted-foreground break-all">{detail.qualifiedName}</p>
        </div>
      </div>

      {detail.description && <p className="text-sm text-muted-foreground leading-relaxed">{detail.description}</p>}

      <div className="space-y-1.5 text-xs text-muted-foreground bg-secondary rounded-lg px-3 py-2">
        <div className="flex items-center gap-2">
          <span className="font-medium">{t('mcpRegistryTransport')}:</span>
          <span className="px-2 py-0.5 rounded bg-primary/10 text-primary font-mono">{detail.transportType}</span>
        </div>
        <div className="flex items-start gap-2">
          <span className="font-medium shrink-0">{isStdio ? t('mcpRegistryCommand') : t('mcpRegistryEndpoint')}:</span>
          <code className="font-mono text-foreground break-all">{target}</code>
        </div>
      </div>

      <div className="flex items-start gap-2 rounded-lg border border-amber-200 dark:border-amber-900 bg-amber-50 dark:bg-amber-950/30 px-3 py-2.5">
        <IconAlertTriangle className="w-4 h-4 text-amber-600 dark:text-amber-400 mt-0.5 shrink-0" />
        <div className="space-y-1 text-xs text-amber-700 dark:text-amber-300">
          <p>{isStdio ? t('mcpRegistryLocalRunNotice') : t('mcpRegistryRemoteNotice')}</p>
          <p>{t('mcpRegistrySecurityNotice')}</p>
        </div>
      </div>

      {detail.inputs.length > 0 && (
        <div className="space-y-3">
          <h4 className="text-sm font-medium text-foreground">{t('mcpRegistryConfiguration')}</h4>
          {detail.inputs.map((input) => (
            <InputField
              key={input.name}
              input={input}
              value={values[input.name] ?? ''}
              onChange={(value) => setValues((prev) => ({ ...prev, [input.name]: value }))}
            />
          ))}
        </div>
      )}

      {error && (
        <div className="rounded-lg border border-destructive/30 bg-destructive/10 px-4 py-3 text-sm text-destructive-text">
          {error}
        </div>
      )}

      <div className="flex items-center justify-end gap-3 pt-2">
        <button
          onClick={onCancel}
          className="px-4 py-2 rounded-lg text-sm text-muted-foreground hover:text-foreground transition-colors"
        >
          {t('mcpCancel')}
        </button>
        <button
          onClick={handleInstall}
          disabled={installing}
          className="flex items-center gap-2 px-4 py-2 bg-primary text-primary-foreground rounded-lg text-sm font-medium hover:bg-primary/90 transition-colors disabled:opacity-50"
        >
          {installing && <IconLoader className="w-3.5 h-3.5 animate-spin" />}
          {t('mcpRegistryInstallAndScan')}
        </button>
      </div>
    </div>
  );
}
