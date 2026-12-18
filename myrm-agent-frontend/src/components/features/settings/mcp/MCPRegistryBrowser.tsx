import { useState, useCallback, useEffect, useRef, memo } from 'react';
import { useTranslations } from 'next-intl';
import { IconSearch, IconLoader } from '@/components/features/icons/PremiumIcons';
import { searchMCPRegistry, type MCPRegistryServer } from '@/services/mcpRegistry';
import { MCPRegistryCard } from './MCPRegistryCard';

const DEBOUNCE_MS = 300;
/** The backend lists the first page for anything shorter; below this the typed text is not a search yet. */
const MIN_SEARCH_CHARS = 3;

interface MCPRegistryBrowserProps {
  installedNames: Set<string>;
  onSelectInstall: (server: MCPRegistryServer) => void;
}

/** A page appended to the list: an entry the registry repeats across pages is kept once. */
function appendNew(current: MCPRegistryServer[], incoming: MCPRegistryServer[]): MCPRegistryServer[] {
  const seen = new Set(current.map((server) => server.qualifiedName));
  return [...current, ...incoming.filter((server) => !seen.has(server.qualifiedName))];
}

export const MCPRegistryBrowser = memo(function MCPRegistryBrowser({
  installedNames,
  onSelectInstall,
}: MCPRegistryBrowserProps) {
  const t = useTranslations('settings');
  const [query, setQuery] = useState('');
  const [servers, setServers] = useState<MCPRegistryServer[]>([]);
  // The cursor belongs to the search that returned it: "Load more" keeps asking that search while a new one is pending.
  const [next, setNext] = useState<{ query: string; cursor: string } | null>(null);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const seqRef = useRef(0);

  const fetchPage = useCallback(async (searchQuery: string, cursor: string | null) => {
    const seq = ++seqRef.current;
    setLoading(true);
    setFailed(false);
    try {
      const result = await searchMCPRegistry(searchQuery, cursor);
      if (seq !== seqRef.current) {
        return;
      }
      const incoming = result.servers ?? [];
      setServers((prev) => (cursor ? appendNew(prev, incoming) : incoming));
      setNext(result.nextCursor ? { query: searchQuery, cursor: result.nextCursor } : null);
    } catch {
      if (seq === seqRef.current) {
        setFailed(true);
      }
    } finally {
      if (seq === seqRef.current) {
        setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    if (debounceRef.current) {
      clearTimeout(debounceRef.current);
    }
    debounceRef.current = setTimeout(() => {
      void fetchPage(query.trim(), null);
    }, DEBOUNCE_MS);
    return () => {
      if (debounceRef.current) {
        clearTimeout(debounceRef.current);
      }
    };
  }, [query, fetchPage]);

  const typed = query.trim();

  return (
    <div className="flex flex-col space-y-3">
      <div className="space-y-1.5">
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
        <p className="text-[11px] text-muted-foreground">
          {typed.length > 0 && typed.length < MIN_SEARCH_CHARS
            ? t('mcpRegistrySearchMinChars', { count: MIN_SEARCH_CHARS })
            : t('mcpRegistryBrowseNotice')}
        </p>
      </div>

      {failed && (
        <div className="flex items-center justify-between gap-3 rounded-lg border border-destructive/30 bg-destructive/10 px-4 py-3 text-sm text-destructive-text">
          <span className="min-w-0">{t('mcpRegistryLoadFailed')}</span>
          {/* A cursor the registry no longer accepts never works again, so a retry starts the list over. */}
          <button
            type="button"
            onClick={() => void fetchPage(typed, null)}
            className="shrink-0 text-xs font-medium underline"
          >
            {t('mcpRegistryReload')}
          </button>
        </div>
      )}

      {loading && servers.length === 0 ? (
        <div className="flex items-center justify-center py-8 text-sm text-muted-foreground">
          <IconLoader className="w-4 h-4 animate-spin mr-2" />
          {t('mcpRegistryLoading')}
        </div>
      ) : servers.length === 0 && !loading && !failed ? (
        <div className="text-sm text-muted-foreground py-8 text-center">
          {typed.length >= MIN_SEARCH_CHARS
            ? t('mcpRegistryNoResultsFor', { query: typed })
            : t('mcpRegistryNoResults')}
        </div>
      ) : (
        <div className="space-y-2">
          {servers.map((server) => (
            <MCPRegistryCard
              key={server.qualifiedName}
              server={server}
              installed={installedNames.has(server.qualifiedName)}
              onInstall={onSelectInstall}
            />
          ))}
        </div>
      )}

      {!loading && next && (
        <div className="flex justify-center pt-1">
          <button
            type="button"
            onClick={() => void fetchPage(next.query, next.cursor)}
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
