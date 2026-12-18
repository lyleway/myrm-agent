import { memo } from 'react';
import { useTranslations } from 'next-intl';
import { IconDownload, IconExternalLink, IconPlug } from '@/components/features/icons/PremiumIcons';
import type { MCPRegistryServer } from '@/services/mcpRegistry';

interface MCPRegistryCardProps {
  server: MCPRegistryServer;
  installed: boolean;
  onInstall: (server: MCPRegistryServer) => void;
}

/** The publisher part of a registry name: `io.github.acme/weather` → `io.github.acme`. */
function publisherOf(qualifiedName: string): string {
  const separator = qualifiedName.indexOf('/');
  return separator > 0 ? qualifiedName.slice(0, separator) : '';
}

const actionClass =
  'shrink-0 ml-3 flex items-center gap-1.5 px-3 py-1.5 rounded-lg transition-colors text-xs font-medium';

export const MCPRegistryCard = memo(function MCPRegistryCard({ server, installed, onInstall }: MCPRegistryCardProps) {
  const t = useTranslations('settings');
  const publisher = publisherOf(server.qualifiedName);
  const installable = server.installOptions.length > 0;
  const hosted = server.installOptions.some((option) => option.transport !== 'stdio');
  const local = server.installOptions.some((option) => option.transport === 'stdio');

  return (
    <div className="flex items-center justify-between p-3 bg-secondary rounded-lg border border-border hover:bg-muted/50 transition-colors">
      <div className="flex items-center space-x-3 min-w-0 flex-1">
        {server.iconUrl ? (
          <img
            src={server.iconUrl}
            alt=""
            loading="lazy"
            referrerPolicy="no-referrer"
            className="w-8 h-8 rounded-lg shrink-0 object-contain bg-muted"
          />
        ) : (
          <div className="w-8 h-8 rounded-lg shrink-0 bg-primary/10 flex items-center justify-center">
            <IconPlug className="w-4 h-4 text-primary" />
          </div>
        )}
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium text-foreground truncate">{server.displayName}</p>
          {server.description && (
            <p className="text-xs text-muted-foreground line-clamp-2 mt-0.5">{server.description}</p>
          )}
          <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 mt-1 text-[10px] text-muted-foreground">
            {publisher && <span className="truncate max-w-[12rem]">{publisher}</span>}
            {server.version && <span>v{server.version}</span>}
            {hosted && <span>{t('mcpRegistryKindRemote')}</span>}
            {local && <span>{t('mcpRegistryKindLocal')}</span>}
            {!installable && <span>{t('mcpRegistryManualSetup')}</span>}
          </div>
        </div>
      </div>
      {installed ? (
        <span className={`${actionClass} text-muted-foreground`}>{t('mcpRegistryInstalled')}</span>
      ) : installable ? (
        <button
          type="button"
          onClick={() => onInstall(server)}
          className={`${actionClass} bg-primary text-primary-foreground hover:bg-primary/90`}
        >
          <IconDownload className="w-3.5 h-3.5" />
          {t('mcpRegistryInstall')}
        </button>
      ) : (
        server.homepage && (
          <a
            href={server.homepage}
            target="_blank"
            rel="noopener noreferrer"
            className={`${actionClass} border border-border text-foreground hover:bg-muted`}
          >
            <IconExternalLink className="w-3.5 h-3.5" />
            {t('mcpRegistryDetails')}
          </a>
        )
      )}
    </div>
  );
});
