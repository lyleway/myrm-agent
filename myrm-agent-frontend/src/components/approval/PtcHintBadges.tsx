'use client';

/**
 * [INPUT]
 * - lucide-react icons
 * - @/lib/approval/ptcTrace::PtcClaims (POS: 提供方对一个工具的声明：破坏性、访问外部)
 *
 * [OUTPUT]
 * - PtcHintBadges: MCP 工具提供方声明的 destructive / open-world 徽章，以及宿主自己判断的「可能涉及付款」徽章
 *
 * [POS]
 * ApprovalDetails 标题行（脚本调用的工具声明的并集）与 PtcTraceSummary 每个工具行共用的徽章组。声明类只提示更小心，
 * 不出现「只读」：提供方自称只读不是事实，卡片在决策点不得拿它劝人放心；付款类是宿主按工具名与参数读出的，措辞不带「声明」。
 */

import { Banknote, Globe, Terminal } from 'lucide-react';

import type { PtcClaims } from '@/lib/approval/ptcTrace';
import { cn } from '@/lib/utils/classnameUtils';

interface PtcHintBadgesProps {
  annotations: PtcClaims;
  /** The host reads the tool as a payment or transfer. */
  spends?: boolean;
  t: (key: string) => string;
  className?: string;
  badgeClassName?: string;
}

/** Badges for what calls for care about a tool: what its provider declares (destructive, open-world) and a payment. */
export default function PtcHintBadges({ annotations, spends, t, className, badgeClassName }: PtcHintBadgesProps) {
  if (!annotations.destructiveHint && !annotations.openWorldHint && !spends) {
    return null;
  }

  const baseBadge = badgeClassName ?? 'inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-medium border';

  return (
    <span className={cn('flex items-center gap-1.5', className)}>
      {spends ? (
        <span
          className={cn(
            baseBadge,
            'bg-rose-50 dark:bg-rose-950/30 text-rose-700 dark:text-rose-400 border-rose-200 dark:border-rose-800',
          )}
          title={t('ptc.spendTitle')}
        >
          <Banknote className="w-3 h-3 mr-1" />
          {t('ptc.spendLabel')}
        </span>
      ) : null}
      {annotations.destructiveHint ? (
        <span
          className={cn(
            baseBadge,
            'bg-red-50 dark:bg-red-950/30 text-red-700 dark:text-red-400 border-red-200 dark:border-red-800',
          )}
          title={t('ptc.destructiveTitle')}
        >
          <Terminal className="w-3 h-3 mr-1" />
          {t('ptc.destructiveLabel')}
        </span>
      ) : null}
      {annotations.openWorldHint ? (
        <span
          className={cn(
            baseBadge,
            'bg-amber-50 dark:bg-amber-950/30 text-amber-700 dark:text-amber-400 border-amber-200 dark:border-amber-800',
          )}
          title={t('ptc.openWorldTitle')}
        >
          <Globe className="w-3 h-3 mr-1" />
          {t('ptc.openWorldLabel')}
        </span>
      ) : null}
    </span>
  );
}
