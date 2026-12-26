'use client';

/**
 * [INPUT]
 * - ./SessionExportModal (POS: 多格式脱敏导出对话框)
 * - @/hooks/billing/useFeatureEntitlements, @/lib/deploy-mode (POS: VNC 菜单项权益门禁)
 * - @/lib/visualDesktopEvents::OPEN_VISUAL_DESKTOP_EVENT (POS: 打开 VNC 实时桌面面板)
 * - @/store/useDesktopInspectorStore, @/store/useChatStore (POS: 桌面检视器手动入口)
 *
 * [OUTPUT]
 * - SessionActionsMenu: 会话顶栏最右侧 `···` 溢出菜单，同时在菜单闭合时也挂载导出弹窗并监听 Slash `/export` 事件
 *
 * [POS]
 * 把低频会话级动作（导出、打开实时桌面、桌面检视器）收纳到单一溢出菜单，释放顶栏视觉噪音。
 */

import { useEffect, useState } from 'react';
import { useTranslations } from 'next-intl';
import { Download, LayoutGrid, ListOrdered, MonitorPlay, MoreHorizontal } from 'lucide-react';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/primitives/dropdown-menu';
import { useFeatureEntitlements } from '@/hooks/billing/useFeatureEntitlements';
import { isSandbox } from '@/lib/deploy-mode';
import { OPEN_VISUAL_DESKTOP_EVENT } from '@/lib/visualDesktopEvents';
import useChatStore from '@/store/useChatStore';
import useDesktopInspectorStore from '@/store/useDesktopInspectorStore';
import { useUserQuestionNavStore } from './question-nav/useUserQuestionNavStore';
import { SessionExportModal, type ExportFormatType } from './SessionExportModal';

interface SessionActionsMenuProps {
  chatId: string;
  chatTitle?: string | null;
}

export function SessionActionsMenu({ chatId, chatTitle }: SessionActionsMenuProps) {
  const t = useTranslations('chat');
  const tQuestionNav = useTranslations('questionNav');
  const [exportOpen, setExportOpen] = useState(false);
  const [initialFormat, setInitialFormat] = useState<ExportFormatType | undefined>(undefined);
  const storeTitle = useChatStore((s) => s.chatHistoryItems.find((c) => c.id === chatId)?.title);
  const computerUseEnabled = useChatStore((s) => s.currentBuiltinTools.includes('computer_use'));
  const questionCount = useUserQuestionNavStore((s) => s.questions.length);
  const setOutlineOpen = useUserQuestionNavStore((s) => s.setOutlineOpen);
  const { canUseVnc } = useFeatureEntitlements();
  const showVncEntry = !isSandbox() || canUseVnc;
  const resolvedTitle = chatTitle ?? storeTitle;

  // Keep the Slash `/export [format]` listener mounted even while the menu is closed.
  useEffect(() => {
    const handleOpen = (e: Event) => {
      const customEvent = e as CustomEvent<{ chatId?: string; format?: string }>;
      if (!customEvent.detail?.chatId || customEvent.detail.chatId === chatId) {
        const raw = customEvent.detail?.format?.trim().toLowerCase();
        let matched: ExportFormatType | undefined;
        if (raw === 'zip') {
          matched = 'zip';
        } else if (raw === 'json') {
          matched = 'json';
        } else if (raw === 'markdown' || raw === 'md') {
          matched = 'markdown';
        } else if (raw === 'html') {
          matched = 'html';
        }
        setInitialFormat(matched);
        setExportOpen(true);
      }
    };
    window.addEventListener('myrm:open-session-export', handleOpen);
    return () => window.removeEventListener('myrm:open-session-export', handleOpen);
  }, [chatId]);

  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <button
            type="button"
            data-testid="session-actions-menu-trigger"
            aria-label={t('sessionActions.moreActions')}
            title={t('sessionActions.moreActions')}
            className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-muted-foreground hover:bg-muted/60 hover:text-foreground transition-colors duration-200 motion-reduce:transition-none cursor-pointer"
          >
            <MoreHorizontal className="h-4 w-4" />
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" side="bottom" sideOffset={6} className="w-48 p-1">
          {questionCount >= 2 && (
            <DropdownMenuItem
              onClick={() => setOutlineOpen(true)}
              className="flex items-center gap-2 px-2 py-1.5 rounded-lg text-xs cursor-pointer"
            >
              <ListOrdered className="h-3.5 w-3.5 text-muted-foreground" />
              <span className="flex-1 truncate">{tQuestionNav('outlineDrawerTitle')}</span>
              <span className="tabular-nums text-[10px] text-muted-foreground">{questionCount}</span>
            </DropdownMenuItem>
          )}
          <DropdownMenuItem
            onClick={() => {
              setInitialFormat(undefined);
              setExportOpen(true);
            }}
            className="flex items-center gap-2 px-2 py-1.5 rounded-lg text-xs cursor-pointer"
          >
            <Download className="h-3.5 w-3.5 text-muted-foreground" />
            <span>{t('exportChat.action')}</span>
          </DropdownMenuItem>
          {showVncEntry && (
            <DropdownMenuItem
              onClick={() => window.dispatchEvent(new CustomEvent(OPEN_VISUAL_DESKTOP_EVENT))}
              className="flex items-center gap-2 px-2 py-1.5 rounded-lg text-xs cursor-pointer"
            >
              <MonitorPlay className="h-3.5 w-3.5 text-muted-foreground" />
              <span>{t('sessionActions.openDesktop')}</span>
            </DropdownMenuItem>
          )}
          {computerUseEnabled && (
            <DropdownMenuItem
              onClick={() => useDesktopInspectorStore.getState().togglePanel()}
              className="flex items-center gap-2 px-2 py-1.5 rounded-lg text-xs cursor-pointer"
            >
              <LayoutGrid className="h-3.5 w-3.5 text-muted-foreground" />
              <span>{t('sessionActions.openDesktopInspector')}</span>
            </DropdownMenuItem>
          )}
        </DropdownMenuContent>
      </DropdownMenu>

      <SessionExportModal
        open={exportOpen}
        onOpenChange={setExportOpen}
        chatId={chatId}
        chatTitle={resolvedTitle}
        initialFormat={initialFormat}
      />
    </>
  );
}
