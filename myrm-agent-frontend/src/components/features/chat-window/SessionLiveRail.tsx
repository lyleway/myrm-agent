'use client';

/**
 * [INPUT]
 * - RunStatusChip, WorkingStateBadge, LifeStatusCapsule (POS: 运行态与认知巩固芯片)
 * - BrowserInspectorToggle, BrowserRecordingToggle, DesktopInspectorToggle (POS: 浏览器/桌面实时检查入口)
 * - PendingMemoryBadge (POS: 待审记忆计数微标)
 * - useUserControlStore, useBrowserTakeoverStore, OPEN_VISUAL_DESKTOP_EVENT (POS: 实时桌面接管态)
 *
 * [OUTPUT]
 * - SessionLiveRail: 会话顶栏右侧的实时状态轨，空闲时零占位，活跃时内联聚合所有实时入口
 *
 * [POS]
 * 收敛运行态、检查器与待审记忆等活跃状态入口于会话顶栏内，保持对话画布四角干净。
 */

import { MonitorPlay } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { BrowserInspectorToggle } from '@/components/features/browser-inspector';
import { BrowserRecordingToggle } from '@/components/features/browser-recording';
import RunStatusChip from '@/components/features/copilot/RunStatusChip';
import { DesktopInspectorToggle } from '@/components/features/desktop-inspector';
import PendingMemoryBadge from '@/components/features/memory/pending/PendingMemoryBadge';
import { cn } from '@/lib/utils/classnameUtils';
import { OPEN_VISUAL_DESKTOP_EVENT } from '@/lib/visualDesktopEvents';
import useBrowserTakeoverStore from '@/store/useBrowserTakeoverStore';
import useUserControlStore from '@/store/useUserControlStore';
import { LifeStatusCapsule } from './LifeStatusCapsule';
import WorkingStateBadge from './WorkingStateBadge';

interface SessionLiveRailProps {
  chatId: string;
  onPendingMemoryClick: () => void;
}

export function SessionLiveRail({ chatId, onPendingMemoryClick }: SessionLiveRailProps) {
  const tVnc = useTranslations('billing.vnc');
  const held = useUserControlStore((s) => s.held);
  const managedTakeoverPending = useBrowserTakeoverStore((s) => s.pending && s.uiMode === 'managed');
  const showVncChip = held || managedTakeoverPending;

  return (
    <div className="ml-auto flex shrink-0 items-center gap-1.5">
      <RunStatusChip chatId={chatId} variant="inline" />
      <WorkingStateBadge chatId={chatId} />
      <LifeStatusCapsule currentSessionId={chatId} />
      <BrowserInspectorToggle />
      <BrowserRecordingToggle />
      <DesktopInspectorToggle />
      {showVncChip ? (
        <button
          type="button"
          data-testid="live-desktop-status-chip"
          onClick={() => window.dispatchEvent(new CustomEvent(OPEN_VISUAL_DESKTOP_EVENT))}
          title={tVnc('toggleTitle')}
          aria-label={tVnc('toggleTitle')}
          className={cn(
            'inline-flex h-7 shrink-0 items-center gap-1 rounded-full border px-2 text-xs font-medium cursor-pointer transition-colors motion-reduce:transition-none',
            managedTakeoverPending
              ? 'border-amber-500/40 bg-amber-500 text-white animate-pulse'
              : 'border-primary/30 bg-primary/10 text-primary hover:bg-primary/15',
          )}
        >
          <MonitorPlay size={14} />
        </button>
      ) : null}
      <PendingMemoryBadge onClick={onPendingMemoryClick} />
    </div>
  );
}
