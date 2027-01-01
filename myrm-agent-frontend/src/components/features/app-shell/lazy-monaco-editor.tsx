/**
 * [INPUT]
 * - ./code-editor-impl (POS: CodeMirror 6 实现，懒加载 chunk)
 * - @/lib/theme (POS: 应用明暗主题)
 *
 * [OUTPUT]
 * - LazyMonacoEditor / LazyMonacoDiffEditor: 懒加载的代码编辑器与对比编辑器；主题由本文件统一决定。
 *
 * [POS]
 * 保留原调用方路径与导出名，内部改为 CodeMirror 6；仍禁止调用方传 theme（整页编辑器主题统一由应用明暗决定）。
 */

import dynamic from '@/lib/dynamic';
import { useTheme } from '@/lib/theme';
import { Loader2 } from 'lucide-react';
import type { EditorProps, DiffEditorProps } from '@/lib/code-editor-types';

export type LazyMonacoEditorProps = Omit<EditorProps, 'theme'>;
export type LazyMonacoDiffEditorProps = Omit<DiffEditorProps, 'theme'>;

type EditorThemeName = 'vs' | 'vs-dark';

const Loading = () => (
  <div className="flex items-center justify-center h-full w-full min-h-[400px] bg-muted/30">
    <Loader2 className="w-6 h-6 animate-spin text-muted-foreground" />
  </div>
);

const CodeEditor = dynamic<EditorProps>(
  () => import('./code-editor-impl').then((mod) => mod.CodeEditorImpl),
  { ssr: false, loading: Loading },
);

const DiffCodeEditor = dynamic<DiffEditorProps>(
  () => import('./diff-editor-impl').then((mod) => mod.DiffEditorImpl),
  { ssr: false, loading: Loading },
);

function themeOf(resolvedTheme: string | undefined): EditorThemeName {
  return resolvedTheme === 'dark' ? 'vs-dark' : 'vs';
}

export function LazyMonacoEditor(props: LazyMonacoEditorProps) {
  const { resolvedTheme } = useTheme();
  return <CodeEditor {...props} theme={themeOf(resolvedTheme)} />;
}

export function LazyMonacoDiffEditor(props: LazyMonacoDiffEditorProps) {
  const { resolvedTheme } = useTheme();
  return <DiffCodeEditor {...props} theme={themeOf(resolvedTheme)} />;
}
