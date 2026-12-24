/**
 * [INPUT]
 * - @/hooks/ui/useDragKindZone (POS: 三个拖放区共用的处理器形状 DragHandlers)
 *
 * [OUTPUT]
 * - dragState: 文件、会话、链接三个拖放区与桌面文件夹落点的替身状态和调用记录
 * - makeFileDrag / makeSessionDrag / makeLinkDrag: 构造一个拖放区这一刻返回的值
 * - fileDrag / sessionDrag / linkDrag: 读取替身当前返回的值
 * - resetDragStubs: 把四个替身复位到「没有拖拽」
 *
 * [POS]
 * MessageInput 集成测试共享替身里管拖放的一半：输入区读四个拖放钩子的返回值来决定覆盖层与处理器分流，这里让用例直接摆出
 * 「正在拖入什么」。由 messageInputHarness 导入，所以 vi.mock 先于被测组件的依赖解析生效。
 */
import { vi } from 'vitest';
import type { DragHandlers } from '@/hooks/ui/useDragKindZone';

export interface FileDragState {
  isDragging: boolean;
  dragHandlers: DragHandlers;
}

export interface SessionDragState {
  isSessionDragging: boolean;
  dragHandlers: DragHandlers;
}

export interface LinkDragState {
  isLinkDragging: boolean;
  dragHandlers: DragHandlers;
}

const state = vi.hoisted(() => ({
  fileDrag: { current: undefined as unknown },
  sessionDrag: { current: undefined as unknown },
  linkDrag: { current: undefined as unknown },
  folderDrag: { current: false },
  useDragDrop: vi.fn(),
  usePriorChatComposerDrop: vi.fn(),
  useLinkComposerDrop: vi.fn(),
  useDesktopFolderDrop: vi.fn(),
}));

export const dragState = state;

vi.mock('@/hooks/ui/useDragDrop', () => ({ useDragDrop: state.useDragDrop }));
vi.mock('@/hooks/chat/usePriorChatComposerDrop', () => ({
  usePriorChatComposerDrop: state.usePriorChatComposerDrop,
}));
vi.mock('@/hooks/chat/useLinkComposerDrop', () => ({ useLinkComposerDrop: state.useLinkComposerDrop }));
vi.mock('@/hooks/message-input/useDesktopFolderDrop', () => ({ useDesktopFolderDrop: state.useDesktopFolderDrop }));

function makeDragHandlers(): DragHandlers {
  return { onDragEnter: vi.fn(), onDragOver: vi.fn(), onDragLeave: vi.fn(), onDrop: vi.fn() };
}

export function makeFileDrag(isDragging: boolean): FileDragState {
  return { isDragging, dragHandlers: makeDragHandlers() };
}

export function makeSessionDrag(isSessionDragging: boolean): SessionDragState {
  return { isSessionDragging, dragHandlers: makeDragHandlers() };
}

export function makeLinkDrag(isLinkDragging: boolean): LinkDragState {
  return { isLinkDragging, dragHandlers: makeDragHandlers() };
}

export const fileDrag = (): FileDragState => state.fileDrag.current as FileDragState;
export const sessionDrag = (): SessionDragState => state.sessionDrag.current as SessionDragState;
export const linkDrag = (): LinkDragState => state.linkDrag.current as LinkDragState;

export function resetDragStubs(): void {
  state.fileDrag.current = makeFileDrag(false);
  state.sessionDrag.current = makeSessionDrag(false);
  state.linkDrag.current = makeLinkDrag(false);
  state.folderDrag.current = false;
  state.useDragDrop.mockReset().mockImplementation(() => state.fileDrag.current);
  state.usePriorChatComposerDrop.mockReset().mockImplementation(() => state.sessionDrag.current);
  state.useLinkComposerDrop.mockReset().mockImplementation(() => state.linkDrag.current);
  state.useDesktopFolderDrop.mockReset().mockImplementation(() => ({ isDraggingOver: state.folderDrag.current }));
}
