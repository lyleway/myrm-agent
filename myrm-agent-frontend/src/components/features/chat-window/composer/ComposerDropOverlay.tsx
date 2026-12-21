'use client';

/**
 * [INPUT]
 * - next-intl::useTranslations (POS: 文案)
 * - @/lib/chat/dragPayload::DragKind (POS: 正在拖的类别)
 *
 * [OUTPUT]
 * - ComposerDropOverlay: 拖放进行中盖在输入区上的提示层。
 *
 * [POS]
 * 只展示、不接事件（`pointer-events-none`），拖放仍由表单上的处理器完成。拖的是文件、历史会话还是链接，提示语不同。
 */
import { useTranslations } from 'next-intl';

import type { DragKind } from '@/lib/chat/dragPayload';

interface ComposerDropOverlayProps {
  kind: DragKind;
  /** The files limit the overlay names for a file drag. */
  maxFiles: number;
}

export function ComposerDropOverlay({ kind, maxFiles }: ComposerDropOverlayProps) {
  const t = useTranslations('chat');

  const copy = (() => {
    switch (kind) {
      case 'session':
        return { title: t('dragDrop.sessionTitle'), description: t('dragDrop.sessionDescription') };
      case 'link':
        return { title: t('dragDrop.linkTitle'), description: t('dragDrop.linkDescription') };
      case 'files':
        return { title: t('dragDrop.title'), description: t('dragDrop.description', { max: maxFiles }) };
    }
  })();

  return (
    <div className="absolute inset-0 z-50 flex items-center justify-center bg-primary/10 backdrop-blur-sm border-2 border-dashed border-primary rounded-lg pointer-events-none">
      <div className="text-center">
        <div className="text-2xl font-semibold text-primary mb-2">{copy.title}</div>
        <div className="text-sm text-muted-foreground">{copy.description}</div>
      </div>
    </div>
  );
}
