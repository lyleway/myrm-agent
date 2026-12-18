import { useState, useCallback, useEffect, useRef, memo } from 'react';
import { useTranslations } from 'next-intl';
import { IconSearch, IconLoader } from '@/components/features/icons/PremiumIcons';
import { MCP_REGISTRY_MIN_QUERY_LENGTH, searchMCPRegistry, type MCPRegistryServer } from '@/services/mcpRegistry';
import { MCPRegistryCard } from './MCPRegistryCard';

const DEBOUNCE_MS = 300;
const PAGE_SIZE = 20;

interface MCPRegistryBrowserProps {
  installedNames: Set<string>;
  onSelectInstall: (qualifiedName: string) => void;
}

export const MCPRegistryBrowser = memo(function MCPRegistryBrowser({
  installedNames,
  onSelectInstall,
}: MCPRegistryBrowserProps) {
  const t = useTranslations('settings');
  const [query, setQuery] = useState('');
  const [servers, setServers] = useState<MCPRegistryServer[]>([]);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const seqRef = useRef(0);
  // The text the list on screen was fetched with: a cursor only continues the search that issued it,
  // also when the user has already typed something else and the new search is still debouncing.
  const listTextRef = useRef('');

  // The registry rejects shorter search text: it is not sent, the browse list stays and a hint explains why.
  const trimmed = query.trim();
  const searchText = trimmed.length >= MCP_REGISTRY_MIN_QUERY_LENGTH ? trimmed : '';
  const tooShort = trimmed.length > 0 && searchText === '';

  const fetchPage = useCallback(
    async (text: string, cursor: string | null) => {
      const seq = ++seqRef.current;
      setLoading(true);
      setError(null);
      try {
        const result = await searchMCPRegistry(text, cursor, PAGE_SIZE);
        if (seq !== seqRef.current) {
          return;
        }
        const incoming = result.servers ?? [];
        setServers((prev) => (cursor ? [...prev, ...incoming] : incoming));
        setNextCursor(result.nextCursor);
        if (!cursor) {
          listTextRef.current = text;
        }
      } catch (err) {
        if (seq !== seqRef.current) {
          return;
        }
        setError(err instanceof Error ? err.message : t('mcpRegistryLoadFailed'));
      } finally {
        if (seq === seqRef.current) {
          setLoading(false);
        }
      }
    },
    [t],
  );

  useEffect(() => {
    const timer = setTimeout(() => {
      void fetchPage(searchText, null);
    }, DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [searchText, fetchPage]);

  const filteredServers = servers.filter((s) => !installedNames.has(s.qualifiedName));

  return (
    <div className="flex flex-col space-y-3">
      <div className="relative">
        <IconSearch className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-muted-foreground" />
        <input
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder={t('mcpRegistrySearchPlaceholder')}
          className="w-full rounded-lg border border-border bg-secondary px-3 py-2 pl-9 text-sm text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-primary/40"
        />
      </div>

      {tooShort && (
        <p className="text-xs text-muted-foreground">
          {t('mcpRegistrySearchMinChars', { min: MCP_REGISTRY_MIN_QUERY_LENGTH })}
        </p>
      )}

      {error && (
        <div className="rounded-lg border border-destructive/30 bg-destructive/10 px-4 py-3 text-sm text-destructive-text">
          {error}
        </div>
      )}

      {loading && servers.length === 0 ? (
        <div className="flex items-center justify-center py-8 text-sm text-muted-foreground">
          <IconLoader className="w-4 h-4 animate-spin mr-2" />
          {t('mcpRegistryLoading')}
        </div>
      ) : filteredServers.length === 0 && !loading && !error ? (
        <div className="text-sm text-muted-foreground py-8 text-center">
          {searchText ? t('mcpRegistryNoResultsFor', { query: searchText }) : t('mcpRegistryNoResults')}
        </div>
      ) : (
        <div className="space-y-2">
          {filteredServers.map((server) => (
            <MCPRegistryCard key={server.qualifiedName} server={server} onInstall={onSelectInstall} />
          ))}
        </div>
      )}

      {!loading && nextCursor && (
        <div className="flex justify-center pt-1">
          <button
            type="button"
            onClick={() => void fetchPage(listTextRef.current, nextCursor)}
            className="text-xs font-medium text-primary hover:underline"
          >
            {t('mcpRegistryLoadMore')}
          </button>
        </div>
      )}

      {loading && servers.length > 0 && (
        <div className="flex items-center justify-center py-3 text-xs text-muted-foreground">
          <IconLoader className="w-3.5 h-3.5 animate-spin mr-1.5" />
          {t('mcpRegistryLoading')}
        </div>
      )}
    </div>
  );
});
