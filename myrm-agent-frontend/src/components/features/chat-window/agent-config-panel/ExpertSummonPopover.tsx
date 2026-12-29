'use client';

/**
 * [INPUT]
 * - @/services/agentTemplates::getTemplates, TemplateListItem (POS: 专家与团队模板 DTO)
 * - @/services/templateDiscovery::templateMatchesSearchQuery, resolveTemplateKind (POS: 模板搜索与类型判定)
 * - @/services/templateSummon::instantiateTemplateWithMetrics (POS: 专家召唤统一入口与漏斗埋点)
 * - ./prefillComposerWithUseCase (POS: 召唤后预填输入框且不覆盖草稿)
 * - @/components/primitives/popover (POS: 门户渲染的浮层，避免被选项区的裁切容器切掉)
 *
 * [OUTPUT]
 * - ExpertSummonPopover: 输入框选项区的专家团队一键发现与召唤 Popover 浮层
 *
 * [POS]
 * 输入框选项区「能力」组中的专家发现入口，支持即时预览与召唤闭环。
 * 浮层必须走门户：选项区为动画高度而 overflow-hidden，内联 absolute 浮层会被它裁掉。
 */

import { memo, useEffect, useRef, useState, useMemo, useCallback } from 'react';
import { useTranslations } from 'next-intl';
import { Users, Bot, Search, Plus, Loader2, X, Lightbulb, Users as UsersThree } from 'lucide-react';

import { toast } from 'sonner';
import { useRouter } from 'next/navigation';
import { cn } from '@/lib/utils/classnameUtils';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/primitives/popover';
import { getTemplates, type TemplateListItem } from '@/services/agentTemplates';
import { templateMatchesSearchQuery, resolveTemplateKind } from '@/services/templateDiscovery';
import { instantiateTemplateWithMetrics, extractSummonErrorMessage } from '@/services/templateSummon';
import { recordExpertSummonSearchUsed, recordExpertSummonSurfaceViewed } from '@/services/expertSummonMetrics';
import { prefillComposerWithUseCase } from './prefillComposerWithUseCase';

export interface ExpertSummonPopoverProps {
  onSummoned?: (agentId: string) => void;
}

export const ExpertSummonPopover = memo(function ExpertSummonPopover({ onSummoned }: ExpertSummonPopoverProps) {
  const t = useTranslations('expertSummon');
  const tCommon = useTranslations('common');
  const [open, setOpen] = useState(false);
  const [templates, setTemplates] = useState<TemplateListItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [summoningId, setSummoningId] = useState<string | null>(null);
  const searchInputRef = useRef<HTMLInputElement>(null);
  const router = useRouter();

  useEffect(() => {
    if (!open) {
      return;
    }
    recordExpertSummonSurfaceViewed('flow_pad_inline');
    let active = true;
    const fetchList = async () => {
      setLoading(true);
      try {
        const data = await getTemplates();
        if (active) {
          setTemplates(data);
        }
      } catch {
        if (active) {
          setTemplates([]);
        }
      } finally {
        if (active) {
          setLoading(false);
        }
      }
    };

    void fetchList();
    return () => {
      active = false;
    };
  }, [open]);

  const handleSearchChange = (val: string) => {
    setSearchQuery(val);
    if (val.trim()) {
      recordExpertSummonSearchUsed('flow_pad_inline', val.length);
    }
  };

  const filteredTemplates = useMemo(() => {
    return templates.filter((tpl) => templateMatchesSearchQuery(tpl, searchQuery));
  }, [templates, searchQuery]);

  const handleSummon = useCallback(
    // Every summon entry is disabled while one runs, so a second one cannot start from the UI.
    async (template: TemplateListItem, useCase?: string) => {
      setSummoningId(template.id);
      try {
        const newAgent = await instantiateTemplateWithMetrics({
          templateId: template.id,
          surface: 'flow_pad_inline',
          trigger: useCase ? 'use_case_chip' : 'template_card',
          templateKind: resolveTemplateKind(template.agent_type),
          fromSearch: Boolean(searchQuery.trim()),
          usedUseCase: Boolean(useCase),
        });

        toast.success(t('summonSuccess', { name: template.name }));
        prefillComposerWithUseCase(useCase ?? template.use_cases?.[0]);
        setOpen(false);
        onSummoned?.(newAgent.id);
        router.push(`/chat?agentId=${newAgent.id}`);
      } catch (err) {
        toast.error(extractSummonErrorMessage(err, t('summonFailed')));
      } finally {
        setSummoningId(null);
      }
    },
    [searchQuery, t, onSummoned, router],
  );

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button
          type="button"
          className={cn(
            'flex h-7 items-center gap-1.5 rounded-lg border border-border/80 bg-background/80 px-2 text-xs font-medium text-foreground transition-all hover:border-primary/50 hover:bg-muted/80 active:scale-95 shadow-2xs',
            open && 'border-primary text-primary bg-primary/5',
          )}
          title={t('featuredTitle')}
          aria-label={t('featuredTitle')}
          data-testid="expert-summon-popover-trigger"
        >
          <Users size={13} className="text-primary" />
          <span className="hidden sm:inline">{t('teamBadge')}</span>
          <Plus size={12} className="opacity-70" />
        </button>
      </PopoverTrigger>

      <PopoverContent
        align="start"
        side="top"
        sideOffset={8}
        data-testid="expert-summon-popover-menu"
        onOpenAutoFocus={(event) => {
          // Searching is what a viewer wants first; the default focus would land on the close button.
          event.preventDefault();
          searchInputRef.current?.focus();
        }}
        className="flex max-h-[var(--radix-popover-content-available-height)] w-72 flex-col rounded-xl border-border bg-popover/95 p-3 shadow-xl backdrop-blur-md sm:w-80"
      >
        <div className="mb-2 flex items-center justify-between border-b border-border/60 pb-2">
          <div className="flex items-center gap-1.5 text-xs font-semibold">
            <UsersThree size={14} aria-hidden="true" className="text-primary" />
            <span>{t('featuredTitle')}</span>
          </div>
          <button
            type="button"
            onClick={() => setOpen(false)}
            aria-label={tCommon('close')}
            className="rounded-xs p-0.5 text-muted-foreground hover:bg-muted hover:text-foreground"
          >
            <X size={13} />
          </button>
        </div>

        <div className="relative mb-2">
          <Search size={12} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-muted-foreground" />
          <input
            ref={searchInputRef}
            type="text"
            value={searchQuery}
            onChange={(e) => handleSearchChange(e.target.value)}
            placeholder={t('searchPlaceholder')}
            className="w-full rounded-lg border border-border/70 bg-secondary/50 py-1 pl-7 pr-2 text-xs outline-hidden focus:border-primary/50 focus:ring-1 focus:ring-primary/20"
          />
        </div>

        <div className="max-h-60 min-h-0 space-y-1.5 overflow-y-auto pr-1 [scrollbar-width:thin]">
          {loading ? (
            <div className="flex items-center justify-center py-6 text-xs text-muted-foreground">
              <Loader2 size={14} className="animate-spin mr-1.5 text-primary" />
              {t('loading')}
            </div>
          ) : filteredTemplates.length === 0 ? (
            <div className="py-6 text-center text-xs text-muted-foreground">{t('empty')}</div>
          ) : (
            filteredTemplates.map((template) => {
              const isTeam = template.agent_type === 'team';
              const isSummoning = summoningId === template.id;

              return (
                <div
                  key={template.id}
                  className="group flex flex-col rounded-lg border border-border/50 bg-card/60 p-2 transition-colors hover:border-primary/40 hover:bg-primary/5"
                >
                  <div className="flex items-start justify-between gap-1.5">
                    <div className="flex items-center gap-1.5">
                      {isTeam ? (
                        <Users size={14} className="text-indigo-500 shrink-0" />
                      ) : (
                        <Bot size={14} className="text-emerald-500 shrink-0" />
                      )}
                      <span className="text-xs font-medium text-foreground">{template.name}</span>
                      <span className="rounded-xs bg-muted px-1 py-0.2 text-[9px] text-muted-foreground">
                        {isTeam ? t('teamBadge') : t('expertBadge')}
                      </span>
                    </div>
                    <button
                      type="button"
                      disabled={Boolean(summoningId)}
                      onClick={() => void handleSummon(template)}
                      className="inline-flex h-5 items-center gap-1 rounded-sm bg-primary/10 px-1.5 text-[10px] font-medium text-primary transition-colors hover:bg-primary hover:text-primary-foreground disabled:opacity-50"
                    >
                      {isSummoning ? <Loader2 size={10} className="animate-spin" /> : <Plus size={10} />}
                      {t('summonButton')}
                    </button>
                  </div>

                  {template.description && (
                    <p className="mt-1 line-clamp-2 text-[11px] text-muted-foreground">{template.description}</p>
                  )}

                  {template.use_cases && template.use_cases.length > 0 && (
                    <div className="mt-1.5 flex flex-wrap gap-1">
                      {template.use_cases.slice(0, 2).map((uc, i) => (
                        <button
                          key={i}
                          type="button"
                          disabled={Boolean(summoningId)}
                          onClick={() => void handleSummon(template, uc)}
                          className="inline-flex max-w-[200px] items-center gap-1 rounded-xs border border-border/40 bg-background/50 px-1.5 py-0.5 text-[9px] text-muted-foreground transition-colors hover:border-primary/30 hover:text-primary"
                          title={uc}
                        >
                          <Lightbulb size={10} aria-hidden="true" className="shrink-0 text-amber-500" />
                          <span className="truncate">{uc}</span>
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              );
            })
          )}
        </div>
      </PopoverContent>
    </Popover>
  );
});
