import { memo, useId, useState } from 'react';
import { useTranslations } from 'next-intl';
import { IconKey, IconLoader } from '@/components/features/icons/PremiumIcons';
import { Button } from '@/components/primitives/button';
import { registrySecretKey, type McpRegistryInstallRequest } from '@/lib/utils/mcp-config';
import type { MCPRegistryInput, MCPRegistryInstallOption, MCPRegistryServer } from '@/services/mcpRegistry';

const fieldClass =
  'w-full rounded-lg border border-border bg-secondary px-3 py-2 text-sm text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-primary/40 font-mono';

interface InputFieldProps {
  input: MCPRegistryInput;
  value: string;
  onChange: (value: string) => void;
}

function InputField({ input, value, onChange }: InputFieldProps) {
  const t = useTranslations('settings');
  const id = useId();
  const hint = input.required ? t('mcpRegistryRequired') : t('mcpRegistryOptional');

  return (
    <div className="space-y-1">
      <label htmlFor={id} className="flex items-center gap-1 font-mono text-xs font-medium text-foreground">
        {input.name}
        {input.required && <span className="text-destructive-text">*</span>}
      </label>
      {input.description && <p className="text-[11px] text-muted-foreground">{input.description}</p>}
      {input.choices.length > 0 ? (
        <select id={id} value={value} onChange={(e) => onChange(e.target.value)} className={fieldClass}>
          <option value="">{hint}</option>
          {input.choices.map((choice) => (
            <option key={choice} value={choice}>
              {choice}
            </option>
          ))}
        </select>
      ) : (
        <input
          id={id}
          type="text"
          value={value}
          onChange={(e) => onChange(e.target.value)}
          placeholder={hint}
          className={fieldClass}
        />
      )}
    </div>
  );
}

interface MCPInstallOptionFormProps {
  server: MCPRegistryServer;
  option: MCPRegistryInstallOption;
  onInstall: (request: McpRegistryInstallRequest) => Promise<void>;
  onCancel: () => void;
}

/** Everything the chosen install option asks of the user: values for plain inputs, a list of the secrets to add later. */
export const MCPInstallOptionForm = memo(function MCPInstallOptionForm({
  server,
  option,
  onInstall,
  onCancel,
}: MCPInstallOptionFormProps) {
  const t = useTranslations('settings');
  const plainInputs = option.inputs.filter((input) => !input.secret);
  const secretInputs = option.inputs.filter((input) => input.secret);
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(plainInputs.map((input) => [input.name, input.default ?? ''])),
  );
  const [installing, setInstalling] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleInstall = async () => {
    const missing = plainInputs.filter((input) => input.required && !values[input.name]?.trim());
    if (missing.length > 0) {
      setError(t('mcpRegistryMissingRequired', { fields: missing.map((input) => input.name).join(', ') }));
      return;
    }
    setInstalling(true);
    setError(null);
    try {
      await onInstall({ server, option, values });
    } catch {
      setError(t('mcpRegistryInstallFailed'));
    } finally {
      setInstalling(false);
    }
  };

  return (
    <div className="space-y-4">
      {plainInputs.length > 0 && (
        <section className="space-y-3">
          <h4 className="text-sm font-medium text-foreground">{t('mcpRegistryConfiguration')}</h4>
          {plainInputs.map((input) => (
            <InputField
              key={`${input.target}:${input.name}`}
              input={input}
              value={values[input.name] ?? ''}
              onChange={(value) => setValues((prev) => ({ ...prev, [input.name]: value }))}
            />
          ))}
        </section>
      )}

      {secretInputs.length > 0 && (
        <section className="space-y-2">
          <h4 className="text-sm font-medium text-foreground">{t('mcpRegistrySecretsTitle')}</h4>
          <p className="text-[11px] text-muted-foreground">{t('mcpRegistrySecretsHint')}</p>
          {secretInputs.map((input) => (
            <div
              key={`${input.target}:${input.name}`}
              className="flex items-start gap-2 rounded-lg border border-border bg-secondary px-3 py-2"
            >
              <IconKey className="mt-0.5 h-3.5 w-3.5 shrink-0 text-muted-foreground" />
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-x-2">
                  <code className="break-all font-mono text-xs text-foreground">
                    {registrySecretKey(server, input)}
                  </code>
                  <span className="text-[10px] text-muted-foreground">
                    {input.required ? t('mcpRegistryRequired') : t('mcpRegistryOptional')}
                  </span>
                </div>
                {input.description && <p className="mt-0.5 text-[11px] text-muted-foreground">{input.description}</p>}
              </div>
            </div>
          ))}
        </section>
      )}

      {error && (
        <div className="rounded-lg border border-destructive/30 bg-destructive/10 px-4 py-3 text-sm text-destructive-text">
          {error}
        </div>
      )}

      <div className="flex items-center justify-end gap-3 pt-2">
        <Button variant="ghost" onClick={onCancel}>
          {t('mcpCancel')}
        </Button>
        <Button onClick={() => void handleInstall()} disabled={installing}>
          {installing && <IconLoader className="animate-spin" />}
          {t('mcpRegistryInstallAndScan')}
        </Button>
      </div>
    </div>
  );
});
