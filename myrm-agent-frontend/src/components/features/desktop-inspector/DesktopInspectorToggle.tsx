'use client';

import React, { useEffect } from 'react';
import { cn } from '@/lib/utils/classnameUtils';
import { LayoutGrid } from 'lucide-react';
import { useTranslations } from 'next-intl';
import useChatStore from '@/store/useChatStore';
import useDesktopInspectorStore, { selectScopedDesktopViewData } from '@/store/useDesktopInspectorStore';
import { useClosePanelOnChatSwitch } from '@/hooks/inspector/useClosePanelOnChatSwitch';
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/components/primitives/tooltip';

const DesktopInspectorToggle: React.FC = () => {
  const t = useTranslations('chat.desktopInspector');
  const chatId = useChatStore((state) => state.chatId?.trim() ?? '');
  const computerUseEnabled = useChatStore((state) => state.currentBuiltinTools.includes('computer_use'));
  const { isDesktopActive, isOpen, togglePanel, closePanel, viewData } = useDesktopInspectorStore();
  const hasScopedView = Boolean(selectScopedDesktopViewData(viewData, chatId));

  const isVisible = (isDesktopActive && hasScopedView) || isOpen;

  useEffect(() => {
    if (!computerUseEnabled && !isDesktopActive && isOpen) {
      closePanel();
    }
  }, [computerUseEnabled, isDesktopActive, isOpen, closePanel]);

  useClosePanelOnChatSwitch(chatId, isOpen, closePanel);

  if (!isVisible) {
    return null;
  }

  const tooltipText = !isDesktopActive ? t('enabledHint') : t('toggleTitle');

  return (
    <TooltipProvider delayDuration={300}>
      <Tooltip>
        <TooltipTrigger asChild>
          <button
            type="button"
            onClick={togglePanel}
            className={cn(
              'inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full border transition-colors duration-200 motion-reduce:transition-none cursor-pointer',
              isOpen
                ? 'border-primary/40 bg-primary text-primary-foreground'
                : 'border-border/60 bg-card text-foreground hover:bg-muted',
            )}
            title={tooltipText}
            aria-label={tooltipText}
          >
            <LayoutGrid size={14} />
          </button>
        </TooltipTrigger>
        <TooltipContent side="bottom" className="text-xs max-w-[220px]">
          {tooltipText}
        </TooltipContent>
      </Tooltip>
    </TooltipProvider>
  );
};

export default React.memo(DesktopInspectorToggle);
