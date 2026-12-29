/**
 * DiffViewer - 统一 Diff 可视化组件
 *
 * [INPUT]
 * - hooks/shared/useDiffParser::useDiffParser (POS: diff 解析 Hook)
 * - lib/diff/parseUnifiedDiff::buildSplitPairs (POS: Split 视图配对算法)
 * - lib/diff/parseUnifiedDiff::inferLanguage (POS: 文件路径语言推断)
 * - prism-react-renderer::Highlight (POS: 语法高亮引擎)
 * - lib/syntax/prism::resolveLanguage (POS: 已注册全部语法的 Prism 与语言校验)
 * - features/files/FileTypeIcon (POS: 文件图标组件)
 * - next-intl::useTranslations (POS: 工具栏与空态文案)
 *
 * [OUTPUT]
 * - DiffViewer: 通用 Diff 对比预览组件
 *   - 支持 Unified / Split 视图模式（左右配对对齐）
 *   - Prism 语法高亮（根据文件扩展名推断语言）
 *   - 新增/删除行数统计、复制、视图切换
 * - DiffViewerProps: 组件 Props 类型
 *
 * [POS]
 * lib/diff 层的共享 Diff 可视化组件。提供 Unified 和 Split 两种视图模式，
 * 由 InlineDiffViewer 等表现层组件作为薄包装层引用。
 */

'use client';

import React, { memo, useState, useCallback, useMemo } from 'react';
import { useTranslations } from 'use-intl';
import { motion, AnimatePresence } from 'framer-motion';
import { X, Copy, Check, SplitSquareHorizontal, AlignJustify, FileEdit, Plus, Minus } from 'lucide-react';
import { cn } from '@/lib/utils/classnameUtils';
import { Highlight } from 'prism-react-renderer';
import { resolveLanguage } from '@/lib/syntax/prism';
import { syntaxThemeFor, type SyntaxTheme } from '@/lib/syntax/theme';
import { useTheme } from 'next-themes';
import { useDiffParser } from '@/hooks/shared/useDiffParser';
import type { DiffLine, DiffHunk, SplitPair } from '@/lib/diff/parseUnifiedDiff';
import { buildSplitPairs, inferLanguage } from '@/lib/diff/parseUnifiedDiff';
import { FileTypeIcon } from '@/components/features/files/FileTypeIcon';
import { writeToClipboard } from '@/lib/utils/clipboardUtils';

export interface DiffViewerProps {
  diff: string;
  filePath?: string;
  onClose?: () => void;
  defaultViewMode?: 'unified' | 'split';
  className?: string;
  /** Skip chrome header/toolbar for inline embedding in dialogs and cards. */
  embedded?: boolean;
  maxHeight?: string | number;
}

type ViewMode = 'unified' | 'split';

// --------------- 行渲染子组件 ---------------

function getLineBackground(type: DiffLine['type']): string {
  switch (type) {
    case 'addition':
      return 'bg-green-500/10 dark:bg-green-500/20';
    case 'deletion':
      return 'bg-red-500/10 dark:bg-red-500/20';
    case 'header':
      return 'bg-blue-500/10 dark:bg-blue-500/20';
    default:
      return '';
  }
}

/** 行号列：增删由行底色与前缀符号表达，行号统一用次要文字色（明暗主题及增删行底色上对比度都不低于 4.5:1） */
const LINE_NUMBER_CLASS = 'w-12 text-right pr-2 py-0.5 select-none border-r border-border/50 text-muted-foreground';

/** 前缀符号（+/-）的颜色：浅色主题用 800 / 700 档，保证落在增删行底色上不低于 4.5:1 */
function getLineSignStyle(type: DiffLine['type']): string {
  switch (type) {
    case 'addition':
      return 'text-green-800 dark:text-green-400';
    case 'deletion':
      return 'text-red-700 dark:text-red-400';
    default:
      return 'text-muted-foreground';
  }
}

function getLinePrefix(type: DiffLine['type']): string {
  switch (type) {
    case 'addition':
      return '+';
    case 'deletion':
      return '-';
    default:
      return ' ';
  }
}

/** 语法高亮单行内容 */
const HighlightedContent: React.FC<{
  content: string;
  language: string;
  prismTheme: SyntaxTheme;
}> = memo(({ content, language, prismTheme }) => {
  const grammar = resolveLanguage(language, content);
  if (grammar === 'text' || !content.trim()) {
    return <code className="flex-1 py-0.5 pr-4 whitespace-pre overflow-x-auto">{content}</code>;
  }

  return (
    <Highlight theme={prismTheme} code={content} language={grammar}>
      {({ tokens, getTokenProps }) => (
        <code className="flex-1 py-0.5 pr-4 whitespace-pre overflow-x-auto">
          {tokens[0]?.map((token, k) => {
            const { key: _key, ...rest } = getTokenProps({ token, key: k });
            return <span key={k} {...rest} style={{ ...rest.style, backgroundColor: 'transparent' }} />;
          })}
        </code>
      )}
    </Highlight>
  );
});
HighlightedContent.displayName = 'HighlightedContent';

/** Unified 视图单行 */
const UnifiedDiffLine: React.FC<{
  line: DiffLine;
  language: string;
  prismTheme: SyntaxTheme;
}> = memo(({ line, language, prismTheme }) => {
  const bgClass = getLineBackground(line.type);
  const signClass = getLineSignStyle(line.type);

  if (line.type === 'header') {
    return (
      <div className={cn('flex font-mono text-xs', bgClass)}>
        <span className="px-2 py-0.5 whitespace-nowrap text-blue-600 dark:text-blue-400 font-medium">
          {line.content}
        </span>
      </div>
    );
  }

  return (
    <div className={cn('flex font-mono text-xs hover:bg-muted/50', bgClass)}>
      <span className={LINE_NUMBER_CLASS}>{line.oldLineNumber ?? ''}</span>
      <span className={LINE_NUMBER_CLASS}>{line.newLineNumber ?? ''}</span>
      <span className={cn('w-6 text-center py-0.5 font-bold', signClass)}>{getLinePrefix(line.type)}</span>
      <HighlightedContent content={line.content} language={language} prismTheme={prismTheme} />
    </div>
  );
});
UnifiedDiffLine.displayName = 'UnifiedDiffLine';

/** Split 视图的半侧内容 */
const SplitHalf: React.FC<{
  line: DiffLine | null;
  side: 'left' | 'right';
  language: string;
  prismTheme: SyntaxTheme;
}> = memo(({ line, side, language, prismTheme }) => {
  const isDeletion = line?.type === 'deletion';
  const isAddition = line?.type === 'addition';
  const bgClass = isDeletion
    ? 'bg-red-500/10 dark:bg-red-500/20'
    : isAddition
      ? 'bg-green-500/10 dark:bg-green-500/20'
      : '';
  const lineNumber = side === 'left' ? line?.oldLineNumber : line?.newLineNumber;

  return (
    <div className={cn('flex-1 flex', side === 'left' ? 'border-r border-border' : '', bgClass)}>
      <span className={LINE_NUMBER_CLASS}>{lineNumber ?? ''}</span>
      {line ? (
        <HighlightedContent content={line.content} language={language} prismTheme={prismTheme} />
      ) : (
        <code className="flex-1 py-0.5 px-2">&nbsp;</code>
      )}
    </div>
  );
});
SplitHalf.displayName = 'SplitHalf';

/** Split 视图配对行 */
const SplitDiffLine: React.FC<{
  pair: SplitPair;
  language: string;
  prismTheme: SyntaxTheme;
}> = memo(({ pair, language, prismTheme }) => (
  <div className="flex font-mono text-xs">
    <SplitHalf line={pair.left} side="left" language={language} prismTheme={prismTheme} />
    <SplitHalf line={pair.right} side="right" language={language} prismTheme={prismTheme} />
  </div>
));
SplitDiffLine.displayName = 'SplitDiffLine';

/** Hunk 内容渲染 */
const HunkContent: React.FC<{
  hunk: DiffHunk;
  viewMode: ViewMode;
  language: string;
  prismTheme: SyntaxTheme;
}> = memo(({ hunk, viewMode, language, prismTheme }) => {
  const splitPairs = useMemo(() => (viewMode === 'split' ? buildSplitPairs(hunk.lines) : []), [hunk.lines, viewMode]);

  if (viewMode === 'unified') {
    return (
      <>
        {hunk.lines.map((line, i) => (
          <UnifiedDiffLine key={i} line={line} language={language} prismTheme={prismTheme} />
        ))}
      </>
    );
  }

  return (
    <>
      {splitPairs.map((pair, i) => (
        <SplitDiffLine key={i} pair={pair} language={language} prismTheme={prismTheme} />
      ))}
    </>
  );
});
HunkContent.displayName = 'HunkContent';

// --------------- 主组件 ---------------

export const DiffViewer: React.FC<DiffViewerProps> = memo(
  ({ diff, filePath, onClose, defaultViewMode = 'unified', className, embedded = false, maxHeight }) => {
    const t = useTranslations('diffViewer');
    const [viewMode, setViewMode] = useState<ViewMode>(defaultViewMode);
    const [copied, setCopied] = useState(false);
    const { resolvedTheme } = useTheme();

    const parsed = useDiffParser(diff);
    const displayPath = filePath || parsed.filePath || t('unknownFile');
    const language = useMemo(() => resolveLanguage(inferLanguage(displayPath)), [displayPath]);

    const prismTheme = syntaxThemeFor(resolvedTheme);

    const handleCopy = useCallback(async () => {
      try {
        await writeToClipboard(diff);
        setCopied(true);
        setTimeout(() => setCopied(false), 2000);
      } catch {
        console.error('Failed to copy diff');
      }
    }, [diff]);

    const toggleViewMode = useCallback(() => {
      setViewMode((prev) => (prev === 'unified' ? 'split' : 'unified'));
    }, []);

    const content = (
      <>
        {!embedded && (
          <div className="flex items-center justify-between px-2 sm:px-4 py-2 bg-muted/50 border-b border-border">
            <div className="flex items-center gap-1.5 sm:gap-2 min-w-0">
              <FileEdit className="h-4 w-4 text-orange-500 shrink-0" />
              <FileTypeIcon filename={displayPath} className="h-4 w-4 shrink-0 hidden sm:block" />
              <span className="text-sm font-medium truncate max-w-[120px] sm:max-w-[300px]" title={displayPath}>
                {displayPath.split('/').pop()}
              </span>
              <div className="flex items-center gap-1.5 sm:gap-2 ml-1 sm:ml-2 text-xs shrink-0">
                <span className="flex items-center gap-0.5 text-green-600 dark:text-green-400">
                  <Plus className="h-3 w-3" />
                  {parsed.additions}
                </span>
                <span className="flex items-center gap-0.5 text-red-600 dark:text-red-400">
                  <Minus className="h-3 w-3" />
                  {parsed.deletions}
                </span>
              </div>
            </div>

            <div className="flex items-center gap-0.5 sm:gap-1 shrink-0">
              <button
                onClick={toggleViewMode}
                className="p-1.5 rounded hover:bg-muted transition-colors hidden sm:block"
                title={viewMode === 'unified' ? t('splitView') : t('unifiedView')}
              >
                {viewMode === 'unified' ? (
                  <SplitSquareHorizontal className="h-4 w-4" />
                ) : (
                  <AlignJustify className="h-4 w-4" />
                )}
              </button>
              <button
                onClick={handleCopy}
                className="p-1.5 rounded hover:bg-muted transition-colors"
                title={t('copyDiff')}
              >
                {copied ? <Check className="h-4 w-4 text-green-500" /> : <Copy className="h-4 w-4" />}
              </button>
              {onClose && (
                <button onClick={onClose} className="p-1.5 rounded hover:bg-muted transition-colors" title={t('close')}>
                  <X className="h-4 w-4" />
                </button>
              )}
            </div>
          </div>
        )}

        <div
          className={cn('overflow-auto', embedded ? 'max-h-[300px]' : 'max-h-[400px]')}
          style={maxHeight !== undefined ? { maxHeight } : undefined}
        >
          {parsed.isBinary ? (
            <div className="p-4 text-center text-muted-foreground">{t('binaryChanged')}</div>
          ) : parsed.hunks.length === 0 ? (
            <div className="p-4 text-center text-muted-foreground">{t('noChanges')}</div>
          ) : (
            <AnimatePresence mode="wait">
              <motion.div
                key={viewMode}
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                exit={{ opacity: 0 }}
                transition={{ duration: 0.15 }}
              >
                {parsed.hunks.map((hunk, i) => (
                  <HunkContent key={i} hunk={hunk} viewMode={viewMode} language={language} prismTheme={prismTheme} />
                ))}
              </motion.div>
            </AnimatePresence>
          )}
        </div>
      </>
    );

    if (embedded) {
      return <div className={cn('overflow-hidden text-xs font-mono', className)}>{content}</div>;
    }

    return (
      <motion.div
        initial={{ opacity: 0, y: 10 }}
        animate={{ opacity: 1, y: 0 }}
        exit={{ opacity: 0, y: 10 }}
        className={cn('bg-background border border-border rounded-lg overflow-hidden', className)}
      >
        {content}
      </motion.div>
    );
  },
);

DiffViewer.displayName = 'DiffViewer';

export default DiffViewer;
