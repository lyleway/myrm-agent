import { memo, useState } from 'react';
import { useTranslations } from 'next-intl';
import { IconPlug, IconDownload } from '@/components/features/icons/PremiumIcons';
import type { MCPRegistryServer } from '@/services/mcpRegistry';

interface MCPRegistryCardProps {
  server: MCPRegistryServer;
  onInstall: (qualifiedName: string) => void;
}

function deriveAuthor(qualifiedName: string): string {
  const parts = qualifiedName.split('/');
  return parts.length > 1 ? parts[0] : '';
}

export const MCPRegistryCard = memo(function MCPRegistryCard({ server, onInstall }: MCPRegistryCardProps) {
  const t = useTranslations('settings');
  const author = deriveAuthor(server.qualifiedName);
  // A publisher's icon can 404 or be blocked; the placeholder keeps the row from showing a broken image.
  const [iconFailed, setIconFailed] = useState(false);

  return (
    <div className="flex items-center justify-between p-3 bg-secondary rounded-lg border border-border hover:bg-muted/50 transition-colors group">
      <div className="flex items-center space-x-3 min-w-0 flex-1">
        {server.iconUrl && !iconFailed ? (
          // Icons are publisher-hosted: no referrer, so the registry page is not disclosed to their servers.
          // oxlint-disable-next-line next/no-img-element -- publisher-hosted addresses that next/image cannot optimize
          <img
            src={server.iconUrl}
            alt=""
            loading="lazy"
            referrerPolicy="no-referrer"
            onError={() => setIconFailed(true)}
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
          {author && <p className="text-[10px] text-muted-foreground mt-1 truncate">{author}</p>}
        </div>
      </div>
      {server.installable ? (
        <button
          onClick={(e) => {
            e.stopPropagation();
            onInstall(server.qualifiedName);
          }}
          className="shrink-0 ml-3 flex items-center gap-1.5 px-3 py-1.5 bg-primary text-primary-foreground rounded-lg hover:bg-primary/90 transition-colors text-xs font-medium"
        >
          <IconDownload className="w-3.5 h-3.5" />
          {t('mcpRegistryInstall')}
        </button>
      ) : (
        <div className="shrink-0 ml-3 flex flex-col items-end gap-1">
          <span className="text-[10px] text-muted-foreground">{t('mcpRegistryUnsupported')}</span>
          {server.homepage && (
            <a
              href={server.homepage}
              target="_blank"
              rel="noopener noreferrer"
              className="text-xs font-medium text-primary hover:underline"
            >
              {t('mcpRegistryOpenPage')}
            </a>
          )}
        </div>
      )}
    </div>
  );
});
