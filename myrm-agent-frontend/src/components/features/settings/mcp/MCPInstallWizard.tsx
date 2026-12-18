import { memo, useId, useState } from 'react';
import { useTranslations } from 'next-intl';
import {
  IconAlertTriangle,
  IconExternalLink,
  IconGlobe,
  IconPlug,
  IconTerminal,
} from '@/components/features/icons/PremiumIcons';
import { cn } from '@/lib/utils/classnameUtils';
import type { McpRegistryInstallRequest } from '@/lib/utils/mcp-config';
import type { MCPRegistryInstallOption, MCPRegistryServer } from '@/services/mcpRegistry';
import { MCPInstallOptionForm } from './MCPInstallOptionForm';

interface MCPInstallWizardProps {
  server: MCPRegistryServer;
  onInstall: (request: McpRegistryInstallRequest) => Promise<void>;
  onCancel: () => void;
}

/** What the option would set up, as the user will see it in the config: the endpoint, or the exact command line. */
function optionSummary(option: MCPRegistryInstallOption): string {
  return option.transport === 'stdio' ? [option.command, ...option.args].join(' ') : (option.url ?? '');
}

export const MCPInstallWizard = memo(function MCPInstallWizard({ server, onInstall, onCancel }: MCPInstallWizardProps) {
  const t = useTranslations('settings');
  const groupName = useId();
  const [selected, setSelected] = useState(0);
  const option = server.installOptions[selected];
  const runsLocally = option.transport === 'stdio';

  return (
    <div className="space-y-5">
      <button
        type="button"
        onClick={onCancel}
        className="text-xs text-muted-foreground transition-colors hover:text-foreground"
      >
        {t('mcpRegistryBackToList')}
      </button>

      <div className="flex items-center gap-3">
        {server.iconUrl ? (
          <img
            src={server.iconUrl}
            alt=""
            referrerPolicy="no-referrer"
            className="h-10 w-10 shrink-0 rounded-lg bg-muted object-contain"
          />
        ) : (
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-primary/10">
            <IconPlug className="h-5 w-5 text-primary" />
          </div>
        )}
        <div className="min-w-0 flex-1">
          <h3 className="truncate text-base font-semibold text-foreground">{server.displayName}</h3>
          <p className="truncate text-xs text-muted-foreground">
            {server.qualifiedName}
            {server.version && ` · v${server.version}`}
          </p>
        </div>
        {server.homepage && (
          <a
            href={server.homepage}
            target="_blank"
            rel="noopener noreferrer"
            className="flex shrink-0 items-center gap-1 text-xs text-primary hover:underline"
          >
            <IconExternalLink className="h-3.5 w-3.5" />
            {t('mcpRegistryDetails')}
          </a>
        )}
      </div>

      {server.description && <p className="text-sm leading-relaxed text-muted-foreground">{server.description}</p>}

      <fieldset className="m-0 min-w-0 border-0 p-0">
        <legend className="mb-2 p-0 text-sm font-medium text-foreground">{t('mcpRegistryChooseOption')}</legend>
        <div className="grid gap-2">
          {server.installOptions.map((candidate, index) => {
            const local = candidate.transport === 'stdio';
            const Icon = local ? IconTerminal : IconGlobe;
            return (
              <label
                key={`${index}:${candidate.transport}`}
                className={cn(
                  'flex cursor-pointer items-start gap-3 rounded-lg border px-3 py-2.5 transition-colors focus-within:ring-2 focus-within:ring-primary/40',
                  index === selected ? 'border-primary bg-primary/5' : 'border-border bg-secondary hover:bg-muted/50',
                )}
              >
                <input
                  type="radio"
                  name={groupName}
                  checked={index === selected}
                  onChange={() => setSelected(index)}
                  className="sr-only"
                />
                <Icon className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" />
                <span className="min-w-0 flex-1">
                  <span className="block text-sm font-medium text-foreground">
                    {local ? t('mcpRegistryOptionLocal') : t('mcpRegistryOptionRemote')}
                  </span>
                  <span className="block break-all font-mono text-[11px] text-muted-foreground">
                    {optionSummary(candidate)}
                  </span>
                </span>
              </label>
            );
          })}
        </div>
      </fieldset>

      <div className="space-y-1.5 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2.5 dark:border-amber-900 dark:bg-amber-950/30">
        <div className="flex items-start gap-2">
          <IconAlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600 dark:text-amber-400" />
          <p className="text-xs text-amber-700 dark:text-amber-300">{t('mcpRegistryThirdPartyNotice')}</p>
        </div>
        {runsLocally && (
          <p className="pl-6 text-xs text-amber-700 dark:text-amber-300">{t('mcpRegistryLocalRunNotice')}</p>
        )}
        <p className="pl-6 text-xs text-amber-700/80 dark:text-amber-300/80">{t('mcpRegistrySecurityNotice')}</p>
      </div>

      <MCPInstallOptionForm key={selected} server={server} option={option} onInstall={onInstall} onCancel={onCancel} />
    </div>
  );
});
