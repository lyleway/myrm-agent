'use client';

import { Gauge, Info, Loader2 } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { cn } from '@/lib/utils/classnameUtils';

export interface Turn1CatalogPreview {
  inline_count: number;
  hidden_count: number;
  /** Core skills the inline budget left out; they are listed by name instead. */
  overflow_count: number;
  catalog_tokens: number;
  search_mounted: boolean;
}

/** What one switched-on built-in tool toggle adds to every turn's context, measured by the server. */
export interface ToolCost {
  /** Built-in tool toggle ID. */
  id: string;
  tokens: number;
}

export interface ToolContextCostMeterProps {
  isEvaluating: boolean;
  /** Switched-on built-in toggles, heaviest first. */
  toolCosts: ToolCost[];
  /** MCP servers of the draft; their tool definitions are known only once a server connects, so they carry no tokens. */
  mcpServerCount: number;
  staleCoreSkillCount: number;
  isSmartPruning?: boolean;
  onSmartPrune: () => void;
  catalogPreview?: Turn1CatalogPreview | null;
  showTurn1Catalog?: boolean;
}

interface CostRow {
  key: string;
  label: string;
  tokens: number;
}

/** The bar fades with the rank of a segment, so it reads without a colour per tool. */
const SEGMENT_SHADES = ['bg-primary', 'bg-primary/70', 'bg-primary/50', 'bg-primary/35', 'bg-primary/20'] as const;
const shadeOf = (rank: number) => SEGMENT_SHADES[Math.min(rank, SEGMENT_SHADES.length - 1)];

export function ToolContextCostMeter({
  isEvaluating,
  toolCosts,
  mcpServerCount,
  staleCoreSkillCount,
  isSmartPruning = false,
  onSmartPrune,
  catalogPreview = null,
  showTurn1Catalog = false,
}: ToolContextCostMeterProps) {
  const t = useTranslations('agent.configEditor.contextCost');
  const tPanel = useTranslations('agent.configPanel');

  const skillCatalogTokens = catalogPreview?.catalog_tokens ?? 0;
  const rows: CostRow[] = [
    ...toolCosts.map(({ id, tokens }) => ({ key: id, label: tPanel(`builtinToolNames.${id}`), tokens })),
    ...(skillCatalogTokens > 0 ? [{ key: 'skill-catalog', label: t('skillCatalog'), tokens: skillCatalogTokens }] : []),
  ].sort((a, b) => b.tokens - a.tokens);
  const totalTokens = rows.reduce((sum, row) => sum + row.tokens, 0);

  return (
    <div
      data-testid="tool-context-cost"
      data-state={isEvaluating ? 'evaluating' : 'ready'}
      className="p-3 rounded-xl bg-muted/30 border border-border/50 space-y-2 mb-4"
    >
      <div className="flex items-center justify-between gap-3 text-sm">
        <span className="font-medium text-foreground flex items-center gap-1.5 min-w-0">
          <Gauge size={14} className="text-primary shrink-0" />
          <span data-testid="tool-context-cost-title" className="truncate">
            {t('title')}
          </span>
        </span>
        <span
          data-testid="tool-context-cost-total"
          data-tokens={isEvaluating ? undefined : totalTokens}
          className={cn(
            'font-mono text-xs shrink-0',
            isEvaluating ? 'text-muted-foreground animate-pulse' : 'text-foreground font-semibold',
          )}
        >
          {isEvaluating ? t('evaluating') : t('tokens', { tokens: totalTokens })}
        </span>
      </div>
      <div
        data-testid="tool-context-cost-bar"
        className="h-2 w-full bg-muted rounded-full overflow-hidden flex"
        aria-hidden
      >
        {isEvaluating ? (
          <div className="h-full w-full bg-muted-foreground/30 animate-pulse" />
        ) : (
          rows.map((row, rank) => (
            <div
              key={row.key}
              className={cn('h-full transition-all duration-500', shadeOf(rank))}
              style={{ width: `${(row.tokens / totalTokens) * 100}%` }}
            />
          ))
        )}
      </div>

      {isEvaluating ? (
        <p className="text-xs text-muted-foreground opacity-50">{t('evaluatingHint')}</p>
      ) : (
        <>
          {rows.length > 0 && (
            <ul className="grid grid-cols-1 sm:grid-cols-2 gap-x-4 gap-y-1">
              {rows.map((row, rank) => (
                <li
                  key={row.key}
                  data-testid="tool-context-cost-row"
                  data-row-id={row.key}
                  data-tokens={row.tokens}
                  className="flex items-center justify-between gap-2 text-xs min-w-0"
                >
                  <span className="flex items-center gap-1.5 min-w-0">
                    <span aria-hidden className={cn('size-2 rounded-full shrink-0', shadeOf(rank))} />
                    <span className="truncate text-foreground">{row.label}</span>
                  </span>
                  <span className="font-mono text-muted-foreground shrink-0">
                    {t('tokens', { tokens: row.tokens })}
                  </span>
                </li>
              ))}
            </ul>
          )}
          {mcpServerCount > 0 && (
            <p className="text-xs text-muted-foreground">{t('mcpServers', { count: mcpServerCount })}</p>
          )}
          <p data-testid="tool-context-cost-note" className="text-xs text-muted-foreground">
            {t('baselineNote')}
          </p>
        </>
      )}

      {showTurn1Catalog && catalogPreview && !isEvaluating && (
        <div className="mt-2 p-2 rounded-lg bg-muted/40 border border-border/60 space-y-1">
          <p className="text-xs font-medium text-foreground">{t('turn1CatalogTitle')}</p>
          <p className="text-xs font-mono text-muted-foreground">
            {t('turn1CatalogSummary', {
              inline: catalogPreview.inline_count,
              hidden: catalogPreview.hidden_count,
              tokens: catalogPreview.catalog_tokens,
              searchState: catalogPreview.search_mounted ? t('turn1CatalogSearchOn') : t('turn1CatalogSearchOff'),
            })}
          </p>
          {catalogPreview.overflow_count > 0 && (
            <p className="text-xs text-amber-600 dark:text-amber-400">
              {t('turn1CatalogOverCapHint', {
                inline: catalogPreview.inline_count,
                overflow: catalogPreview.overflow_count,
              })}
            </p>
          )}
        </div>
      )}

      {staleCoreSkillCount > 0 && !isEvaluating && (
        <div
          data-testid="tool-context-cost-stale"
          className="mt-2 p-2 rounded-lg bg-primary/10 border border-primary/20 flex items-start gap-2"
        >
          <Info size={16} className="text-primary mt-0.5 shrink-0" />
          <div className="flex-1">
            <p className="text-xs text-foreground font-medium">
              {t('staleSkillsNotice', { count: staleCoreSkillCount })}
            </p>
            <button
              type="button"
              data-testid="tool-context-cost-smart-prune"
              disabled={isSmartPruning}
              onClick={onSmartPrune}
              className={cn(
                'text-xs font-bold text-primary mt-1 inline-flex items-center gap-1',
                isSmartPruning ? 'opacity-60 cursor-not-allowed' : 'hover:underline',
              )}
            >
              {isSmartPruning ? <Loader2 size={12} className="animate-spin" /> : null}
              {isSmartPruning ? t('smartPruneRunning') : t('smartPrune')}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
