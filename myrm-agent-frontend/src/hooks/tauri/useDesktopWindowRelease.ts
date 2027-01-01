/**
 * [INPUT]
 * - @/lib/desktop/windowLifecycle (POS: 主窗口释放事件名、确认命令)
 * - @/store/useWorkspaceDraftStore (POS: 工作区未保存文字的内存草稿快照/恢复)
 * - @/hooks/shared/useDraftPersistence (POS: 聊天输入草稿的待落盘值 flush)
 * - @tauri-apps/api/event::listen / @tauri-apps/api/window::getCurrentWindow (主窗口事件与标签)
 *
 * [OUTPUT]
 * - useDesktopWindowRelease: 主窗口挂载时恢复上次释放保存的工作区草稿，并监听释放事件，
 *   同步把草稿写入本地存储后确认 Rust 销毁窗口。
 *
 * [POS]
 * 「保存草稿后释放窗口」的页面侧唯一入口。挂在 PageLayout（所有产品页共同根），只有主窗口
 * 注册；会话窗/应用窗/宠物层不参与主窗口释放。不改变浏览器里主窗口的行为。
 */

import { useEffect } from 'react';
import { isTauriRuntime } from '@/lib/deploy-mode';
import {
  acknowledgeWindowRelease,
  WINDOW_SAVE_DRAFTS_EVENT,
} from '@/lib/desktop/windowLifecycle';
import {
  exportWorkspaceDraftsForRelease,
  restoreWorkspaceDraftsFromRelease,
} from '@/store/useWorkspaceDraftStore';
import { flushPendingDraftPersistence } from '@/hooks/shared/useDraftPersistence';

export function useDesktopWindowRelease(): void {
  useEffect(() => {
    if (!isTauriRuntime()) {
      return;
    }

    let disposed = false;
    const cleanup: { unlisten?: () => void } = {};

    const setup = async () => {
      try {
        const { getCurrentWindow } = await import('@tauri-apps/api/window');
        const current = getCurrentWindow();
        if (typeof current.label !== 'string' || current.label !== 'main') {
          return;
        }
        restoreWorkspaceDraftsFromRelease();
        const { listen } = await import('@tauri-apps/api/event');
        const dispose = await listen(WINDOW_SAVE_DRAFTS_EVENT, () => {
          const workspaceSaved = exportWorkspaceDraftsForRelease();
          const composerSaved = flushPendingDraftPersistence();
          void acknowledgeWindowRelease(workspaceSaved && composerSaved);
        });
        if (disposed) {
          dispose();
          return;
        }
        cleanup.unlisten = dispose;
      } catch {
        // 非桌面桥或测试环境：保持普通浏览器行为。
      }
    };

    void setup();

    return () => {
      disposed = true;
      cleanup.unlisten?.();
    };
  }, []);
}
