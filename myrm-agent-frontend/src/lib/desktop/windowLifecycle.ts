/**
 * [INPUT]
 * - @/lib/deploy-mode::isTauriRuntime (POS: Tauri 运行时判定)
 * - @tauri-apps/api/core::invoke (POS: Rust 窗口生命周期命令通道，动态 import)
 *
 * [OUTPUT]
 * - WINDOW_SAVE_DRAFTS_EVENT: 主窗口释放前由 Rust 发给前端的保存草稿事件名
 * - PendingDesktopEvent / takePendingWindowEvents: 取回主窗口释放期间排队的关键事件
 * - acknowledgeWindowRelease: 草稿保存完成后确认释放主窗口
 *
 * [POS]
 * 桌面主窗口「保存草稿后释放窗口」的前端契约：释放前保存内存中的草稿并确认；主窗口重建后，
 * Appshot / Inline Input / 主题包等关键事件不从窗口生命周期里丢失，由对应监听器按事件名取回补发。
 */

import { isTauriRuntime } from '@/lib/deploy-mode';

export const WINDOW_SAVE_DRAFTS_EVENT = 'app:save-drafts-and-release';

export interface PendingDesktopEvent {
  event: string;
  payload: unknown;
}

/** 取回主窗口释放期间排队的指定事件（Rust 只取匹配项，其余留给其他监听者）。 */
export async function takePendingWindowEvents(events: string[]): Promise<PendingDesktopEvent[]> {
  if (!isTauriRuntime()) {
    return [];
  }
  try {
    const { invoke } = await import('@tauri-apps/api/core');
    const pending = await invoke<PendingDesktopEvent[]>('take_pending_window_events', { events });
    return Array.isArray(pending) ? pending : [];
  } catch {
    return [];
  }
}

/**
 * 响应主窗口释放握手：草稿全部落盘成功（draftsSaved=true）时通知 Rust 销毁主窗口释放 WebView 内存；
 * 落盘失败（draftsSaved=false）时通知 Rust 改为仅隐藏窗口，保住内存中的未保存草稿。
 * draftsSaved 必须显式传入，禁止缺省 true 的 fail-open。
 */
export async function acknowledgeWindowRelease(draftsSaved: boolean): Promise<void> {
  if (!isTauriRuntime()) {
    return;
  }
  try {
    const { invoke } = await import('@tauri-apps/api/core');
    await invoke('acknowledge_window_release', { draftsSaved });
  } catch {
    // Rust 侧在未收到确认时会隐藏主窗口保住草稿；确认失败不阻塞页面。
  }
}
