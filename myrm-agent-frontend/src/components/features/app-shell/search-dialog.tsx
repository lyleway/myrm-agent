'use client';

import { useState, useEffect, useRef, useCallback, useMemo, forwardRef } from 'react';
import { createPortal } from 'react-dom';
import { Search, X, Loader2, Calendar } from 'lucide-react';
import { useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { toast } from 'sonner';
import { HISTORY_SEARCH_MAX_LENGTH } from '@/lib/constants/chat-history-search';
import { cn } from '@/lib/utils/classnameUtils';
import { searchChatHistory, type SearchResult } from '@/services/chatHistorySearch';
import useChatStore from '@/store/useChatStore';
import { SearchResultCard } from './SearchResultCard';
import { computePresetRange, type TimePreset } from './search-time-presets';

interface SearchDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Called once the user has taken a result (opened it or cited it), as opposed to dismissing the dialog. */
  onPick?: () => void;
  className?: string;
  children: React.ReactNode;
}

export function SearchDialog({ open, onOpenChange, onPick, className, children }: SearchDialogProps) {
  const t = useTranslations();
  const router = useRouter();
  const inputRef = useRef<HTMLInputElement>(null);
  const [mounted, setMounted] = useState(false);
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<SearchResult[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [hasSearched, setHasSearched] = useState(false);
  const [timePreset, setTimePreset] = useState<TimePreset>(null);
  const [showTimeFilter, setShowTimeFilter] = useState(false);
  const debounceRef = useRef<ReturnType<typeof setTimeout>>(undefined);

  const timeRange = useMemo(() => computePresetRange(timePreset), [timePreset]);

  useEffect(() => {
    setMounted(true);
    return () => {
      if (debounceRef.current) {
        clearTimeout(debounceRef.current);
      }
    };
  }, []);

  useEffect(() => {
    if (open) {
      const timer = setTimeout(() => inputRef.current?.focus(), 100);
      document.body.style.overflow = 'hidden';
      return () => {
        clearTimeout(timer);
        document.body.style.overflow = '';
      };
    }
    setQuery('');
    setResults([]);
    setTotal(0);
    setHasSearched(false);
    setTimePreset(null);
    setShowTimeFilter(false);
    document.body.style.overflow = '';
  }, [open]);

  // Cmd+K / Ctrl+K global shortcut
  useEffect(() => {
    const handleGlobalKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key === 'k') {
        e.preventDefault();
        onOpenChange(!open);
      }
    };
    window.addEventListener('keydown', handleGlobalKeyDown);
    return () => window.removeEventListener('keydown', handleGlobalKeyDown);
  }, [open, onOpenChange]);

  const doSearch = useCallback(async (q: string, since?: string, until?: string) => {
    if (!q.trim()) {
      setResults([]);
      setTotal(0);
      setHasSearched(false);
      return;
    }
    setLoading(true);
    setHasSearched(true);
    try {
      const data = await searchChatHistory(q.trim(), 20, 0, since, until);
      setResults(data.items);
      setTotal(data.total);
    } catch {
      setResults([]);
      setTotal(0);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (query.trim()) {
      if (debounceRef.current) {
        clearTimeout(debounceRef.current);
      }
      debounceRef.current = setTimeout(() => doSearch(query, timeRange.since, timeRange.until), 300);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [timePreset]);

  const handleChange = useCallback(
    (e: React.ChangeEvent<HTMLInputElement>) => {
      const value = e.target.value;
      setQuery(value);
      if (debounceRef.current) {
        clearTimeout(debounceRef.current);
      }
      debounceRef.current = setTimeout(() => doSearch(value, timeRange.since, timeRange.until), 300);
    },
    [doSearch, timeRange],
  );

  const handleKeyDown = useCallback(
    (e: React.KeyboardEvent) => {
      if (e.key === 'Escape') {
        onOpenChange(false);
      }
    },
    [onOpenChange],
  );

  const closeAfterPick = useCallback(() => {
    onOpenChange(false);
    onPick?.();
  }, [onOpenChange, onPick]);

  const handleResultClick = useCallback(
    (chatId: string, messageId: string) => {
      router.push(`/${chatId}?highlight=${messageId}`);
      closeAfterPick();
    },
    [router, closeAfterPick],
  );

  const focusComposerInput = useCallback(() => {
    window.setTimeout(() => {
      if (typeof document === 'undefined') {
        return;
      }
      const inputElement = document.querySelector('[data-chat-input]');
      if (inputElement instanceof HTMLTextAreaElement) {
        inputElement.focus();
      }
    }, 100);
  }, []);

  const handleCiteToComposer = useCallback(
    (item: SearchResult) => {
      const title = item.chat_title?.trim() || t('chat.newChat');
      const composerChatId = useChatStore.getState().chatId;
      if (composerChatId && composerChatId === item.chat_id) {
        closeAfterPick();
        toast.info(t('search.citeSameChat'));
        return;
      }
      useChatStore.getState().addMentionReference({
        type: 'prior_chat',
        label: `@chat:${title}`,
        path: item.chat_id,
        fileId: item.chat_id,
        source: 'special',
        size: null,
      });
      closeAfterPick();
      focusComposerInput();
    },
    [closeAfterPick, focusComposerInput, t],
  );

  const handleBackdropClick = useCallback(
    (e: React.MouseEvent) => {
      if (e.target === e.currentTarget) {
        onOpenChange(false);
      }
    },
    [onOpenChange],
  );

  const dialogContent =
    open && mounted ? (
      <div
        className="fixed inset-0 bg-black/30 flex items-start justify-center pt-[10vh] sm:pt-[15vh] z-[9999] px-4 pb-4"
        onClick={handleBackdropClick}
        role="presentation"
      >
        <div
          className={cn(
            'bg-background rounded-xl shadow-2xl border border-border',
            'w-full max-w-2xl max-h-[70vh] flex flex-col overflow-hidden',
            className,
          )}
        >
          {/* Search Input */}
          <div className="flex items-center px-4 py-3 border-b border-border">
            <Search size={18} className="text-muted-foreground mr-3 shrink-0" />
            <input
              ref={inputRef}
              type="text"
              maxLength={HISTORY_SEARCH_MAX_LENGTH}
              data-search-input
              value={query}
              onChange={handleChange}
              onKeyDown={handleKeyDown}
              placeholder={t('search.placeholder')}
              className="flex-1 text-base bg-transparent border-none outline-none text-foreground placeholder:text-muted-foreground/60"
              spellCheck={false}
              autoComplete="off"
            />
            {query && (
              <button
                onClick={() => {
                  setQuery('');
                  setResults([]);
                  setTotal(0);
                  setHasSearched(false);
                  inputRef.current?.focus();
                }}
                className="p-1 hover:bg-muted rounded-full text-muted-foreground transition-colors mr-2"
              >
                <X size={16} />
              </button>
            )}
            <button
              onClick={() => setShowTimeFilter(!showTimeFilter)}
              className={cn(
                'p-1.5 rounded-full transition-colors mr-2',
                showTimeFilter || timePreset ? 'bg-primary/10 text-primary' : 'hover:bg-muted text-muted-foreground',
              )}
              title={t('search.timeFilter')}
            >
              <Calendar size={15} />
            </button>
            <kbd className="hidden sm:inline-flex items-center gap-1 px-1.5 py-0.5 text-[10px] font-medium text-muted-foreground bg-muted rounded border border-border">
              ESC
            </kbd>
          </div>

          {showTimeFilter && (
            <div className="flex items-center gap-1.5 px-4 py-2 border-b border-border bg-muted/20">
              {(['today', 'week', 'month', 'quarter'] as const).map((preset) => (
                <button
                  key={preset}
                  onClick={() => setTimePreset(timePreset === preset ? null : preset)}
                  className={cn(
                    'px-2.5 py-1 text-xs rounded-full transition-colors',
                    timePreset === preset
                      ? 'bg-primary text-primary-foreground'
                      : 'bg-muted hover:bg-muted/80 text-muted-foreground',
                  )}
                >
                  {t(
                    `search.preset${preset.charAt(0).toUpperCase() + preset.slice(1)}` as
                      'search.presetToday' | 'search.presetWeek' | 'search.presetMonth' | 'search.presetQuarter',
                  )}
                </button>
              ))}
              {timePreset && (
                <button
                  onClick={() => setTimePreset(null)}
                  className="ml-auto text-xs text-muted-foreground hover:text-foreground transition-colors flex items-center gap-1"
                >
                  <X size={12} />
                  {t('search.clearTimeFilter')}
                </button>
              )}
            </div>
          )}

          {/* Results Area */}
          <div className="flex-1 overflow-y-auto p-2">
            {loading ? (
              <div className="flex flex-col items-center justify-center py-12 text-muted-foreground">
                <Loader2 className="w-5 h-5 animate-spin mb-2" />
                <span className="text-sm">{t('search.searching')}</span>
              </div>
            ) : hasSearched && results.length === 0 ? (
              <div className="flex flex-col items-center justify-center py-12 text-muted-foreground">
                <Search className="w-7 h-7 mb-3 opacity-20" />
                <span className="text-sm">{t('search.noResults')}</span>
              </div>
            ) : !hasSearched ? (
              <div className="flex flex-col items-center justify-center py-12 text-muted-foreground">
                <Search className="w-7 h-7 mb-3 opacity-15" />
                <span className="text-sm">{t('search.hint')}</span>
              </div>
            ) : (
              <div className="space-y-0.5">
                {results.map((item) => (
                  <SearchResultCard
                    key={item.id}
                    item={item}
                    onOpen={() => handleResultClick(item.chat_id, String(item.id))}
                    onCite={() => handleCiteToComposer(item)}
                  />
                ))}
              </div>
            )}
          </div>

          {/* Footer */}
          {hasSearched && !loading && total > 0 && (
            <div className="px-4 py-2 border-t border-border bg-muted/30 text-xs text-muted-foreground flex justify-between items-center">
              <span>{t('search.resultsCount', { count: total })}</span>
              <kbd className="hidden sm:inline-flex items-center gap-1 px-1.5 py-0.5 text-[10px] font-medium text-muted-foreground bg-muted rounded border border-border">
                ⌘K
              </kbd>
            </div>
          )}
        </div>
      </div>
    ) : null;

  return (
    <>
      {children}
      {mounted && dialogContent && createPortal(dialogContent, document.body)}
    </>
  );
}

interface SearchTriggerProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  placeholder?: string;
  onOpenDialog?: () => void;
  compact?: boolean;
}

export const SearchTrigger = forwardRef<HTMLButtonElement, SearchTriggerProps>(
  ({ placeholder, onOpenDialog, compact = false, className, ...props }, ref) => {
    const t = useTranslations();
    const label = placeholder || t('search.placeholder');

    if (compact) {
      return (
        <button
          ref={ref}
          type="button"
          data-search-trigger
          onClick={onOpenDialog}
          title={label}
          aria-label={label}
          className={cn(
            'inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-xl',
            'bg-background border border-border/60 text-muted-foreground hover:text-foreground hover:bg-muted',
            'transition-colors duration-200 motion-reduce:transition-none cursor-pointer',
            className,
          )}
          {...props}
        >
          <Search size={16} className="shrink-0" />
        </button>
      );
    }

    return (
      <button
        ref={ref}
        data-search-trigger
        onClick={onOpenDialog}
        className={cn(
          'flex items-center gap-2 px-3 h-9 rounded-full',
          'bg-muted/50 border border-border/50',
          'text-sm',
          'hover:bg-muted hover:border-border',
          'transition-all duration-200',
          'w-full',
          className,
        )}
        {...props}
      >
        <Search size={14} className="shrink-0 text-muted-foreground/50" />
        <span className="flex-1 text-left truncate text-muted-foreground/50">{label}</span>
        <kbd className="hidden sm:inline-flex items-center gap-0.5 px-1 py-0.5 text-[10px] font-medium text-muted-foreground/50 bg-muted/80 rounded border border-border/50">
          ⌘K
        </kbd>
      </button>
    );
  },
);

SearchTrigger.displayName = 'SearchTrigger';
