'use client';

/**
 * [INPUT]
 * - ./AgentIdentityChip (POS: 唯一一等智能体身份与快切器)
 * - ./ParentChatLink, ChatCronLink, DashboardWorkspaceLink (POS: 条件上下文链接)
 * - ./SessionLiveRail (POS: 运行态与实时检查内联轨)
 * - ../message-actions/SessionRevertButton (POS: 会话文件回退)
 * - ./SessionActionsMenu (POS: 溢出菜单：导出 / 实时桌面 / 桌面检视)
 * - next-intl recovery.dualTab* (POS: 标签文案)
 *
 * [OUTPUT]
 * - ChatSessionHeader: 唯一 48px 通透单行活跃会话顶栏
 * - ChatWindowTab: 标签取值
 *
 * [POS]
 * ChatWindow 活跃会话顶部工具条，只在有会话 id 时渲染；标签状态由 ChatWindow 持有。
 */

import type { ReactNode } from 'react';
import { Activity, MessageSquare } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { useScrollEdgeFade } from '@/hooks/ui/useScrollEdgeFade';
import SessionRevertButton from '../message-actions/SessionRevertButton';
import { AgentIdentityChip } from './AgentIdentityChip';
import { ChatCronLink } from './ChatCronLink';
import { DashboardWorkspaceLink } from './DashboardWorkspaceLink';
import { ParentChatLink } from './ParentChatLink';
import { SessionActionsMenu } from './SessionActionsMenu';
import { SessionLiveRail } from './SessionLiveRail';

export type ChatWindowTab = 'chat' | 'trace';

interface TabButtonProps {
  active: boolean;
  onClick: () => void;
  icon: ReactNode;
  label: string;
}

const TabButton = ({ active, onClick, icon, label }: TabButtonProps) => (
  <button
    type="button"
    aria-pressed={active}
    aria-label={label}
    title={label}
    onClick={onClick}
    className={`inline-flex h-6 items-center gap-1 rounded-md px-2 text-xs transition-colors motion-reduce:transition-none cursor-pointer ${
      active ? 'bg-background text-foreground shadow-2xs font-medium' : 'text-muted-foreground hover:text-foreground'
    }`}
  >
    {icon}
    <span className="hidden sm:inline">{label}</span>
  </button>
);

interface ChatSessionHeaderProps {
  chatId: string;
  activeTab: ChatWindowTab;
  onTabChange: (tab: ChatWindowTab) => void;
  onPendingMemoryClick: () => void;
}

const ChatSessionHeader = ({ chatId, activeTab, onTabChange, onPendingMemoryClick }: ChatSessionHeaderProps) => {
  const recoveryT = useTranslations('recovery');
  const leftRailFadeRef = useScrollEdgeFade<HTMLDivElement>();
  const liveRailFadeRef = useScrollEdgeFade<HTMLDivElement>();

  return (
    <header className="sticky top-0 z-30 flex h-12 shrink-0 items-center gap-2 border-b border-border/40 bg-background max-lg:pl-14 pr-3 sm:pr-4 lg:px-4">
      {/* Everything in this group belongs to one chat: another chat starts it afresh, so nothing of the last one lingers. */}
      <div
        key={chatId}
        ref={leftRailFadeRef}
        className="scroll-fade-x flex min-w-[88px] sm:min-w-[116px] shrink items-center gap-1.5 overflow-x-auto scrollbar-hide"
      >
        <AgentIdentityChip variant="header" />
        <ParentChatLink chatId={chatId} />
        <ChatCronLink chatId={chatId} />
        <DashboardWorkspaceLink />
      </div>
      <div
        ref={liveRailFadeRef}
        className="scroll-fade-x flex min-w-0 flex-1 items-center justify-start overflow-x-auto scrollbar-hide"
      >
        <SessionLiveRail chatId={chatId} onPendingMemoryClick={onPendingMemoryClick} />
      </div>
      <div className="flex shrink-0 items-center gap-1.5">
        <SessionRevertButton sessionId={chatId} />
        <div className="inline-flex h-7 items-center rounded-lg border border-border/40 bg-muted/60 p-0.5">
          <TabButton
            active={activeTab === 'chat'}
            onClick={() => onTabChange('chat')}
            icon={<MessageSquare className="h-3.5 w-3.5" />}
            label={recoveryT('dualTabChat')}
          />
          <TabButton
            active={activeTab === 'trace'}
            onClick={() => onTabChange('trace')}
            icon={<Activity className="h-3.5 w-3.5 text-amber-500" />}
            label={recoveryT('dualTabTrace')}
          />
        </div>
        <SessionActionsMenu chatId={chatId} />
      </div>
    </header>
  );
};

export default ChatSessionHeader;
