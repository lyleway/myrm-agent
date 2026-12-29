'use client';

import React, { memo, Suspense, useMemo, useRef } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import 'katex/dist/katex.min.css';
import { cn } from '@/lib/utils/classnameUtils';
import { stripYamlFrontmatter } from '@/lib/utils/frontmatter';
import { mathPlugins, normalizeMathDelimiters } from '@/lib/utils/markdownMath';
import MermaidChart from '../../markdown-render-tools/MermaidChart';
import CodeBlock from '../../markdown-render-tools/CodeBlock';
import DocumentSelectionToolbar from '../portal/DocumentSelectionToolbar';

/** Where a relative image or link of a markdown document points. */
type UrlResolver = (url: string) => string;

/** 简单加载状态 */
const LoadingState: React.FC = () => (
  <div className="h-full flex items-center justify-center">
    <div className="animate-spin w-8 h-8 border-2 border-muted-foreground/30 border-t-primary rounded-full" />
  </div>
);

/** 骨架屏每行的宽度（%）：固定值，重渲染时不会跳动 */
const SKELETON_LINE_WIDTHS = [62, 41, 73, 55, 68, 36, 70, 49, 64, 44, 58, 33];

/** 骨架屏加载状态 */
const SkeletonLoader: React.FC = () => (
  <div className="h-full w-full p-4 space-y-3 bg-gray-50 dark:bg-gray-900">
    {SKELETON_LINE_WIDTHS.map((width, i) => (
      <div key={i} className="flex gap-3 animate-pulse">
        <div className="w-8 h-4 rounded bg-gray-200 dark:bg-gray-800" />
        <div
          className="h-4 rounded bg-gray-200 dark:bg-gray-800"
          style={{
            width: `${width}%`,
            animationDelay: `${i * 50}ms`,
          }}
        />
      </div>
    ))}
  </div>
);

interface MarkdownProps {
  content: string;
  resolveUrl?: UrlResolver;
}

/** ReactMarkdown 渲染器 */
const ReactMarkdownRenderer: React.FC<MarkdownProps> = memo(({ content, resolveUrl }) => {
  return (
    <ReactMarkdown
      remarkPlugins={[remarkGfm, ...mathPlugins.remark]}
      rehypePlugins={mathPlugins.rehype}
      components={{
        code: ({
          node: _node,
          className,
          children,
          ...props
        }: {
          node?: unknown;
          className?: string;
          children?: React.ReactNode;
        }) => {
          const match = /language-(\w+)/.exec(className || '');
          const language = match?.[1] || '';
          const value = String(children).replace(/\n$/, '');

          // Mermaid 图表
          if (language === 'mermaid' && value.trim()) {
            return (
              <Suspense fallback={<LoadingState />}>
                <MermaidChart chart={value} />
              </Suspense>
            );
          }

          // 代码块 - 使用专业的 CodeBlock 组件（带语法高亮、行号、复制按钮）
          if (language) {
            return <CodeBlock language={language} value={value} />;
          }

          // 行内代码
          return (
            <code
              className="bg-gray-100 dark:bg-gray-800 text-gray-900 dark:text-gray-100 px-1.5 py-0.5 rounded text-sm"
              {...props}
            >
              {children}
            </code>
          );
        },
        img: ({ node: _node, src, alt, ...props }: { node?: unknown; src?: string | Blob; alt?: string }) => (
          // oxlint-disable-next-line next/no-img-element -- src is an arbitrary address written in the document, which next/image cannot optimize
          <img
            src={typeof src === 'string' && resolveUrl ? resolveUrl(src) : typeof src === 'string' ? src : undefined}
            alt={alt || ''}
            loading="lazy"
            className="rounded-lg shadow-md max-w-full h-auto"
            {...props}
          />
        ),
        a: ({
          node: _node,
          href,
          children,
          ...props
        }: {
          node?: unknown;
          href?: string;
          children?: React.ReactNode;
        }) => (
          <a
            href={href && resolveUrl ? resolveUrl(href) : href}
            target="_blank"
            rel="noopener noreferrer"
            className="text-primary underline hover:text-primary/80"
            {...props}
          >
            {children}
          </a>
        ),
      }}
    >
      {normalizeMathDelimiters(content)}
    </ReactMarkdown>
  );
});
ReactMarkdownRenderer.displayName = 'ReactMarkdownRenderer';

interface MarkdownPreviewProps extends MarkdownProps {
  artifactId?: string;
}

/** Markdown 实时渲染预览组件 */
const MarkdownPreview: React.FC<MarkdownPreviewProps> = memo(({ content, artifactId, resolveUrl }) => {
  const containerRef = useRef<HTMLDivElement>(null);
  // The front matter is metadata about the file, not part of the page. The selection toolbar still gets the whole
  // file: it looks selected text up in it to know where an edit goes.
  const body = useMemo(() => stripYamlFrontmatter(content), [content]);

  return (
    <div
      ref={containerRef}
      className={cn(
        'h-full overflow-auto p-6 relative',
        'bg-background',
        'prose prose-sm dark:prose-invert max-w-none',
        'prose-headings:font-semibold',
        'prose-h1:text-2xl prose-h1:mb-4 prose-h1:mt-6',
        'prose-h2:text-xl prose-h2:mb-3 prose-h2:mt-5',
        'prose-h3:text-lg prose-h3:mb-2 prose-h3:mt-4',
        'prose-p:leading-relaxed prose-p:mb-3',
        'prose-ul:my-2 prose-ol:my-2',
        'prose-li:my-1',
        'prose-code:bg-gray-100 dark:prose-code:bg-gray-800',
        'prose-code:text-gray-900 dark:prose-code:text-gray-100',
        'prose-code:px-1.5 prose-code:py-0.5 prose-code:rounded prose-code:text-sm',
        // The typography plugin wraps inline code in literal backticks; the grey chip already marks it.
        'prose-code:before:content-none prose-code:after:content-none',
        'prose-pre:bg-transparent prose-pre:p-0 prose-pre:m-0',
        'prose-pre:rounded-none prose-pre:shadow-none',
        '[&_pre:not([data-code-block])]:bg-gray-100 [&_pre:not([data-code-block])]:dark:bg-gray-800',
        '[&_pre:not([data-code-block])]:px-3 [&_pre:not([data-code-block])]:py-2',
        '[&_pre:not([data-code-block])]:rounded-lg [&_pre:not([data-code-block])]:text-sm',
        'prose-blockquote:border-l-4 prose-blockquote:border-primary/50 prose-blockquote:pl-4 prose-blockquote:italic',
        'prose-a:text-primary prose-a:underline hover:prose-a:text-primary/80',
        'prose-table:border-collapse prose-th:border prose-th:border-border prose-th:p-2 prose-th:bg-muted',
        'prose-td:border prose-td:border-border prose-td:p-2',
        'prose-img:rounded-lg prose-img:shadow-md',
      )}
    >
      <Suspense fallback={<SkeletonLoader />}>
        <ReactMarkdownRenderer content={body} resolveUrl={resolveUrl} />
      </Suspense>
      {artifactId && <DocumentSelectionToolbar containerRef={containerRef} artifactId={artifactId} content={content} />}
    </div>
  );
});
MarkdownPreview.displayName = 'MarkdownPreview';

interface DocumentPreviewProps extends MarkdownPreviewProps {
  filename?: string;
}

/** 文档/Markdown 预览组件。`resolveUrl` 只作用于 Markdown：宿主决定相对图片与链接指向哪里，不给则原样使用。 */
const DocumentPreview: React.FC<DocumentPreviewProps> = memo(({ content, filename, artifactId, resolveUrl }) => {
  const containerRef = useRef<HTMLDivElement>(null);
  const isMarkdown = filename?.match(/\.(md|markdown|mdx)$/i);

  if (isMarkdown) {
    return <MarkdownPreview content={content} artifactId={artifactId} resolveUrl={resolveUrl} />;
  }

  return (
    <div
      ref={containerRef}
      className={cn(
        'h-full overflow-auto p-6 relative',
        'bg-background',
        'prose prose-sm dark:prose-invert max-w-none',
      )}
    >
      <pre className="whitespace-pre-wrap font-sans text-foreground">{content}</pre>
      {artifactId && <DocumentSelectionToolbar containerRef={containerRef} artifactId={artifactId} content={content} />}
    </div>
  );
});
DocumentPreview.displayName = 'DocumentPreview';

export default DocumentPreview;
