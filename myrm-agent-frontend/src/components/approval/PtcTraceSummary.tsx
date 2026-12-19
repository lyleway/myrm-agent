'use client';

/**
 * [INPUT]
 * - @/lib/approval/ptcTrace::PtcTrace, PtcTraceTool (POS: 脚本的工具、调用、风险与文件，harness 在运行前照脚本文本读出)
 * - @/lib/humanize::mcpToolLabel (POS: MCP 工具按用户认得的服务器名与工具名读出)
 * - @/hooks/shared/useMcpServerNameResolver (POS: 用户给 MCP 服务器起的名字)
 * - @/components/approval/PtcHintBadges (POS: 工具的风险徽章：付款与提供方声明)
 * - @/components/primitives/collapsible (POS: 折叠 UI 原语)
 *
 * [OUTPUT]
 * - PtcTraceSummary: 脚本审批卡的折叠概览：调用了几个工具、几次调用，展开后逐个工具列出调用数、风险与点名的文件
 *
 * [POS]
 * 多工具脚本只有一张审批卡：收起时一行读完规模，涉及付款时在这一行亮出，展开才看每个工具与文件。
 * 概览是运行前照脚本文本读出的预览，只省人读代码的力气；脚本真正发出的调用由服务端逐个判断。
 */

import { ChevronDown, ChevronRight, FileText, ListTree } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { useState } from 'react';

import PtcHintBadges from '@/components/approval/PtcHintBadges';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/primitives/collapsible';
import { useMcpServerNameResolver } from '@/hooks/shared/useMcpServerNameResolver';
import type { PtcClaims, PtcTrace, PtcTraceTool } from '@/lib/approval/ptcTrace';
import { type McpServerNameResolver, type TranslateFn, mcpToolLabel } from '@/lib/humanize';
import { cn } from '@/lib/utils/classnameUtils';

const NO_CLAIMS: PtcClaims = {};

interface ToolRowProps {
  entry: PtcTraceTool;
  t: TranslateFn;
  tHumanize: TranslateFn;
  serverName: McpServerNameResolver;
}

function ToolRow({ entry, t, tHumanize, serverName }: ToolRowProps) {
  // A name that is not an MCP tool's (an import no skill answers to) is shown as the script wrote it.
  const label = mcpToolLabel(entry.tool, tHumanize, serverName);

  return (
    <li data-testid="ptc-trace-tool" className="flex flex-col gap-1.5 px-3 py-2">
      <div className="flex items-start justify-between gap-3">
        <p className="min-w-0 break-words text-xs">
          <span data-testid="ptc-trace-tool-name" className="font-medium">
            {label?.tool ?? entry.tool}
          </span>
          {label ? (
            <span data-testid="ptc-trace-tool-server" className="text-muted-foreground">
              {' '}
              · {label.server}
            </span>
          ) : null}
        </p>
        <span data-testid="ptc-trace-tool-calls" className="shrink-0 text-[11px] tabular-nums text-muted-foreground">
          {entry.calls > 0 ? t('ptcTrace.callCount', { count: entry.calls }) : t('ptcTrace.notCalledDirectly')}
        </span>
      </div>
      <PtcHintBadges annotations={entry.claims} spends={entry.spends} t={t} className="flex-wrap" />
      {entry.paths.length > 0 ? (
        <ul aria-label={t('ptcTrace.paths')} className="flex flex-col gap-0.5">
          {entry.paths.map((path) => (
            <li key={path} className="flex items-start gap-1.5 text-[11px] text-muted-foreground">
              <FileText className="mt-0.5 h-3 w-3 shrink-0" aria-hidden />
              <span className="min-w-0 break-all font-mono">{path}</span>
            </li>
          ))}
        </ul>
      ) : null}
    </li>
  );
}

export default function PtcTraceSummary({ trace }: { trace: PtcTrace }) {
  const t = useTranslations('toolApproval');
  const tHumanize = useTranslations('humanize');
  const serverName = useMcpServerNameResolver();
  const [open, setOpen] = useState(false);
  const spends = trace.highestRisk === 'spend';
  const unlisted = trace.toolCount - trace.tools.length;

  return (
    <Collapsible
      open={open}
      onOpenChange={setOpen}
      data-testid="ptc-trace"
      data-risk={trace.highestRisk}
      className={cn(
        'rounded-xl border bg-muted/30',
        spends ? 'border-rose-300 dark:border-rose-800' : 'border-border/60',
      )}
    >
      <CollapsibleTrigger asChild>
        <button
          type="button"
          className="flex w-full flex-wrap items-center gap-x-2 gap-y-1 rounded-xl px-3 py-2 text-left text-xs transition-colors hover:bg-muted/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          {open ? (
            <ChevronDown className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden />
          ) : (
            <ChevronRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden />
          )}
          <ListTree className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden />
          <span data-testid="ptc-trace-summary" className="min-w-0 font-medium">
            {t('ptcTrace.summary', { tools: trace.toolCount, calls: trace.callCount })}
          </span>
          <PtcHintBadges annotations={NO_CLAIMS} spends={spends} t={t} />
          {trace.truncated ? (
            <span className="inline-flex items-center rounded border border-border bg-background/60 px-1.5 py-0.5 text-[10px] font-medium text-muted-foreground">
              {t('ptcTrace.partial')}
            </span>
          ) : null}
        </button>
      </CollapsibleTrigger>
      <CollapsibleContent>
        <ul aria-label={t('ptcTrace.label')} className="divide-y divide-border/60 border-t border-border/60">
          {trace.tools.map((entry) => (
            <ToolRow key={entry.tool} entry={entry} t={t} tHumanize={tHumanize} serverName={serverName} />
          ))}
        </ul>
        {unlisted > 0 ? (
          <p className="border-t border-border/60 px-3 py-2 text-[11px] text-muted-foreground">
            {t('ptcTrace.moreTools', { count: unlisted })}
          </p>
        ) : null}
        {trace.truncated ? (
          <p className="border-t border-border/60 px-3 py-2 text-[11px] text-amber-700 dark:text-amber-400">
            {t('ptcTrace.incomplete')}
          </p>
        ) : null}
      </CollapsibleContent>
    </Collapsible>
  );
}
