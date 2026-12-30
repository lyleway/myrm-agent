/**
 * Component Preloader Utility
 *
 * 用于在用户 hover 相关入口时预加载代码编辑器 chunk，提升首次交互体验。
 */

let editorPreloadPromise: Promise<void> | null = null;

/** 预加载 CodeMirror 代码编辑器与 diff 编辑器 chunk。 */
export function preloadMonacoEditor(): Promise<void> | null {
  if (!editorPreloadPromise) {
    editorPreloadPromise = Promise.all([
      import('@/components/features/app-shell/code-editor-impl'),
      import('@/components/features/app-shell/diff-editor-impl'),
    ])
      .then(() => undefined)
      .catch((error: unknown) => {
        console.error('[Preload] Failed to load code editor:', error);
        editorPreloadPromise = null;
      });
  }
  return editorPreloadPromise;
}
