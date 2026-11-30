'use client';

/**
 * [INPUT]
 * - @/services/chat::ReferenceSuggestion (POS: Chat API DTO contracts)
 * - @/components/primitives/popover::Popover (POS: Floating panel primitive)
 *
 * [OUTPUT]
 * - ReferenceMentionPopover: renders selectable structured @ reference suggestions.
 *
 * [POS]
 * Structured @ reference suggestion view. Shows workspace, stored-file and special reference candidates for MessageInput.
 * A list with nothing in it says why: still searching, what to type after a bare `@chat:`, or that nothing matched.
 */
import * as React from 'react';
import { FileText, Folder, FileCode, FileJson, Image, Lightbulb, Loader2, MessagesSquare } from 'lucide-react';
import { IconGlow } from '@/components/features/icons/PremiumIcons';
import { Popover, PopoverContent, PopoverAnchor } from '@/components/primitives/popover';
import { useTranslations } from 'next-intl';
import { cn } from '@/lib/utils/classnameUtils';
import type { ReferenceSuggestion } from '@/services/chat';

interface ReferenceMentionPopoverProps {
  open: boolean;
  results: ReferenceSuggestion[];
  selectedIndex: number;
  query: string;
  /** A server search is still open, so an empty list is not the final answer. */
  searching: boolean;
  onSelect: (reference: ReferenceSuggestion) => void;
  /** Ref of the anchor element (the composer input); `current` is read when the popover positions, never during render. */
  anchorRef?: React.RefObject<HTMLElement | null>;
}

const EXT_ICON_MAP: Record<string, React.ElementType> = {
  '.ts': FileCode,
  '.tsx': FileCode,
  '.js': FileCode,
  '.jsx': FileCode,
  '.py': FileCode,
  '.go': FileCode,
  '.rs': FileCode,
  '.java': FileCode,
  '.json': FileJson,
  '.yaml': FileJson,
  '.yml': FileJson,
  '.toml': FileJson,
  '.png': Image,
  '.jpg': Image,
  '.jpeg': Image,
  '.gif': Image,
  '.svg': Image,
  '.webp': Image,
};

function getFileIcon(name: string): React.ElementType {
  const ext = name.includes('.') ? '.' + (name.split('.').pop() ?? '').toLowerCase() : '';
  return EXT_ICON_MAP[ext] ?? FileText;
}

function formatSize(bytes: number | null): string {
  if (bytes === null) {
    return '';
  }
  if (bytes < 1024) {
    return `${bytes}B`;
  }
  if (bytes < 1024 * 1024) {
    return `${(bytes / 1024).toFixed(0)}KB`;
  }
  return `${(bytes / (1024 * 1024)).toFixed(1)}MB`;
}

function highlightMatch(text: string, ranges: Array<[number, number]>): React.ReactNode {
  if (ranges.length === 0) {
    return text;
  }
  const [start, end] = ranges[0];
  if (start < 0 || end <= start || start >= text.length) {
    return text;
  }
  return (
    <>
      {text.slice(0, start)}
      <span className="text-primary font-semibold">{text.slice(start, end)}</span>
      {text.slice(end)}
    </>
  );
}

export const ReferenceMentionPopover: React.FC<ReferenceMentionPopoverProps> = ({
  open,
  results,
  selectedIndex,
  query,
  searching,
  onSelect,
  anchorRef,
}) => {
  const t = useTranslations('chat.fileMention');
  const listRef = React.useRef<HTMLDivElement>(null);

  React.useEffect(() => {
    if (!listRef.current || selectedIndex < 0) {
      return;
    }
    const items = listRef.current.querySelectorAll('[data-mention-item]');
    const target = items[selectedIndex] as HTMLElement | undefined;
    target?.scrollIntoView({ block: 'nearest' });
  }, [selectedIndex]);

  if (!open) {
    return null;
  }

  const isChatMode = query.startsWith('chat:');
  const emptyText = searching
    ? t('searching')
    : query === 'chat:'
      ? t('priorChatHint')
      : isChatMode
        ? t('priorChatEmpty')
        : t('noResults');

  return (
    <Popover open={open} modal={false}>
      {anchorRef && <PopoverAnchor virtualRef={anchorRef} />}
      {/* collisionPadding mirrors the 1rem in max-w, so a popover pushed back into view keeps its margin on both sides. */}
      <PopoverContent
        className="w-[380px] max-w-[calc(100vw-2rem)] p-0 shadow-xl border-border/50"
        side="top"
        align="start"
        sideOffset={8}
        collisionPadding={16}
        onOpenAutoFocus={(e) => e.preventDefault()}
        onInteractOutside={(e) => e.preventDefault()}
      >
        <div className="flex flex-col">
          <div className="px-3 py-2 border-b border-border/50">
            <span className="text-xs font-medium text-muted-foreground">{t('title')}</span>
          </div>

          {/* Special References Hint */}
          {query.length === 0 && (
            <div className="px-3 py-2 bg-muted/20 border-b border-border/30">
              <div className="flex items-start gap-2">
                <Lightbulb className="w-3.5 h-3.5 text-primary/60 shrink-0 mt-0.5" />
                <div className="flex-1 min-w-0">
                  <p className="text-xs text-muted-foreground leading-relaxed">{t('specialReferencesHint')}</p>
                  <div className="flex flex-wrap gap-1.5 mt-1.5">
                    <code className="px-1.5 py-0.5 text-[10px] bg-background/60 rounded border border-border/40 text-primary/80">
                      @staged
                    </code>
                    <code className="px-1.5 py-0.5 text-[10px] bg-background/60 rounded border border-border/40 text-primary/80">
                      @diff
                    </code>
                    <code className="px-1.5 py-0.5 text-[10px] bg-background/60 rounded border border-border/40 text-primary/80">
                      @codebase
                    </code>
                    <code className="px-1.5 py-0.5 text-[10px] bg-background/60 rounded border border-border/40 text-primary/80">
                      @folder:path
                    </code>
                    <code className="px-1.5 py-0.5 text-[10px] bg-background/60 rounded border border-border/40 text-primary/80">
                      @url:link
                    </code>
                    <code className="px-1.5 py-0.5 text-[10px] bg-background/60 rounded border border-border/40 text-primary/80">
                      @chat:title
                    </code>
                    <code className="px-1.5 py-0.5 text-[10px] bg-background/60 rounded border border-border/40 text-primary/80">
                      file:10-20
                    </code>
                  </div>
                </div>
              </div>
            </div>
          )}

          <div ref={listRef} className="max-h-[300px] overflow-y-auto py-1">
            {results.length === 0 ? (
              <div className="py-6 text-center">
                {searching ? (
                  // Same footprint as the folder icon, so the block does not jump when the answer comes in empty.
                  <span className="mx-auto mb-2 flex h-10 w-10 items-center justify-center">
                    <Loader2 className="h-5 w-5 animate-spin text-muted-foreground/50" />
                  </span>
                ) : (
                  <Folder className="w-10 h-10 mx-auto mb-2 text-muted-foreground/30" />
                )}
                <p className="text-sm text-muted-foreground">{emptyText}</p>
              </div>
            ) : (
              results.map((file, index) => {
                const isSpecial = file.source === 'special';
                const isPriorChat = file.reference_type === 'prior_chat';
                const isAgent = file.source === 'agent';
                const isSelected = index === selectedIndex;
                const title = file.basename || file.label;
                const subtitle = file.directory || file.description || file.relative_path || '';
                const Icon = isAgent
                  ? undefined
                  : isPriorChat
                    ? MessagesSquare
                    : isSpecial
                      ? IconGlow
                      : getFileIcon(title);

                const prevFile = index > 0 ? results[index - 1] : null;
                const isFirstAgent = isAgent && (!prevFile || prevFile.source !== 'agent');
                const isFirstPriorChat = isPriorChat && (!prevFile || prevFile.reference_type !== 'prior_chat');
                const isFirstContext =
                  !isAgent &&
                  !isPriorChat &&
                  (!prevFile || prevFile.source === 'agent' || prevFile.reference_type === 'prior_chat');

                return (
                  <React.Fragment key={`${file.reference_type}:${file.relative_path ?? file.file_id ?? file.label}`}>
                    {isFirstAgent && (
                      <div className="px-3 py-1.5 text-xs font-semibold text-primary/80 bg-primary/5 uppercase tracking-wider mt-1 first:mt-0">
                        {t('agentsCategory')}
                      </div>
                    )}
                    {isFirstPriorChat && (
                      <div className="px-3 py-1.5 text-xs font-semibold text-primary/80 bg-primary/5 uppercase tracking-wider mt-1 first:mt-0">
                        {t('priorChatsCategory')}
                      </div>
                    )}
                    {isFirstContext && (
                      <div className="px-3 py-1.5 text-xs font-semibold text-muted-foreground bg-muted/30 uppercase tracking-wider mt-1 first:mt-0">
                        {t('contextCategory')}
                      </div>
                    )}
                    <button
                      data-mention-item
                      type="button"
                      className={cn(
                        'flex items-center gap-3 w-full px-3 py-2 text-left transition-colors',
                        'hover:bg-accent/50',
                        isSelected && 'bg-accent',
                        isSpecial && 'bg-primary/5',
                        isPriorChat && 'bg-primary/5',
                        isAgent && 'bg-primary/10 hover:bg-primary/20',
                      )}
                      onClick={() => onSelect(file)}
                    >
                      {isAgent && file.avatar_url ? (
                        // oxlint-disable-next-line next/no-img-element -- the avatar is a user-supplied arbitrary address (remote or data URL), which next/image cannot optimize
                        <img
                          src={file.avatar_url}
                          alt={title}
                          className="w-5 h-5 rounded-full shrink-0 object-cover border border-primary/20"
                        />
                      ) : isAgent ? (
                        <div className="w-5 h-5 rounded-full shrink-0 bg-primary/20 flex items-center justify-center text-[10px] font-bold text-primary">
                          {title.charAt(0).toUpperCase()}
                        </div>
                      ) : (
                        Icon && (
                          <Icon
                            className={cn('w-4 h-4 shrink-0', isSpecial ? 'text-primary/70' : 'text-muted-foreground')}
                          />
                        )
                      )}
                      <div className="flex-1 min-w-0">
                        <div
                          className={cn(
                            'text-sm truncate flex items-center gap-1.5',
                            isAgent ? 'font-bold text-primary' : 'font-medium',
                          )}
                        >
                          <span className="truncate">
                            {isSpecial ? title : highlightMatch(title, file.match_ranges)}
                          </span>
                          {file.source?.startsWith('external:') && (
                            <span className="px-1.5 py-0.5 text-[10px] rounded font-medium bg-primary/10 text-primary border border-primary/20 shrink-0">
                              {file.source === 'external:claude_code'
                                ? 'Claude Code'
                                : file.source === 'external:codex'
                                  ? 'Codex'
                                  : t('externalSource')}
                            </span>
                          )}
                        </div>
                        <div className="text-xs text-muted-foreground/70 truncate">{subtitle}</div>
                      </div>
                      {file.size !== null && (
                        <span className="text-[10px] text-muted-foreground/50 shrink-0">{formatSize(file.size)}</span>
                      )}
                    </button>
                  </React.Fragment>
                );
              })
            )}
          </div>

          <div className="px-3 py-1.5 border-t border-border/50 flex items-center gap-3 text-[10px] text-muted-foreground/50">
            <span>↑↓ {t('navigate')}</span>
            <span>↵ {t('select')}</span>
            <span>Esc {t('dismiss')}</span>
          </div>
        </div>
      </PopoverContent>
    </Popover>
  );
};
