'use client';

import { useDeferredValue, useState, useRef, useEffect, useLayoutEffect, useCallback } from 'react';
import { useTranslations } from 'use-intl';
import { Button } from '@/components/primitives/button';
import { IconEdit, IconEye } from '@/components/features/icons/PremiumIcons';
import MarkdownContent from '@/components/features/message-box/MarkdownContent';
import { LazyMonacoEditor } from '@/components/features/app-shell/lazy-monaco-editor';
import { WikiEditorToolbar, type ToolbarAction } from './WikiEditorToolbar';
import { buildToolbarEdit } from './markdownToolbarEdit';
import { useIsMobile } from '@/hooks/ui/useMediaQuery';
import { cn } from '@/lib/utils/classnameUtils';
import type { editor, IDisposable } from 'monaco-editor';
import type { Monaco } from '@monaco-editor/react';

interface WikiMarkdownEditorProps {
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  /** Optional transform applied to the preview source (e.g. strip YAML frontmatter). */
  previewTransform?: (source: string) => string;
  onSaveShortcut?: () => void;
  /** Unique suffix used to scope preview heading anchor ids. */
  messageIdSuffix?: string;
  className?: string;
}

export function WikiMarkdownEditor({
  value,
  onChange,
  placeholder,
  previewTransform,
  onSaveShortcut,
  messageIdSuffix = 'editor',
  className,
}: WikiMarkdownEditorProps) {
  const t = useTranslations('settings.wiki.editor');
  const isMobile = useIsMobile();
  const [mobileMode, setMobileMode] = useState<'edit' | 'preview'>('edit');

  const editorInstanceRef = useRef<editor.IStandaloneCodeEditor | null>(null);
  const previewContainerRef = useRef<HTMLDivElement>(null);
  const scrollDisposableRef = useRef<IDisposable | null>(null);

  // Split rendering load: only the source pane changes on every keystroke,
  // the preview renders with the deferred value so React can yield to input.
  const deferredValue = useDeferredValue(value);
  const previewSource = previewTransform ? previewTransform(deferredValue) : deferredValue;

  const handleToolbarActionRef = useRef<((action: ToolbarAction) => void) | null>(null);

  const handleEditorDidMount = (editorInstance: editor.IStandaloneCodeEditor, monaco: Monaco) => {
    editorInstanceRef.current = editorInstance;

    if (onSaveShortcut) {
      editorInstance.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.KeyS, () => {
        onSaveShortcut();
      });
    }

    // Native hotkeys matching toolbar tooltips (Cmd/Ctrl + B, I, K)
    editorInstance.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.KeyB, () => {
      handleToolbarActionRef.current?.('bold');
    });
    editorInstance.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.KeyI, () => {
      handleToolbarActionRef.current?.('italic');
    });
    editorInstance.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.KeyK, () => {
      handleToolbarActionRef.current?.('wikilink');
    });

    // Bind scroll synchronization from Monaco editor to preview container
    scrollDisposableRef.current?.dispose();
    scrollDisposableRef.current = editorInstance.onDidScrollChange((e) => {
      if (isMobile) {
        return;
      }
      const container = previewContainerRef.current;
      if (!container) {
        return;
      }

      requestAnimationFrame(() => {
        const layout = editorInstance.getLayoutInfo();
        const scrollHeight = editorInstance.getScrollHeight() - layout.height;
        if (scrollHeight <= 0) {
          return;
        }

        const ratio = Math.max(0, Math.min(1, e.scrollTop / scrollHeight));
        const targetScrollTop = ratio * (container.scrollHeight - container.clientHeight);
        container.scrollTop = targetScrollTop;
      });
    });

    // Expose the editor for E2E to drive programmatic input (development builds only)
    if (typeof window !== 'undefined' && process.env.NODE_ENV !== 'production') {
      window.__wikiMarkdownEditor = editorInstance;
      (window as unknown as { monaco?: Monaco }).monaco = monaco;
    }
  };

  // Ensure Monaco reference and scroll listeners are cleanly disposed on unmount
  useEffect(() => {
    return () => {
      if (
        process.env.NODE_ENV !== 'production' &&
        typeof window !== 'undefined' &&
        window.__wikiMarkdownEditor === editorInstanceRef.current
      ) {
        delete window.__wikiMarkdownEditor;
      }
      if (scrollDisposableRef.current) {
        scrollDisposableRef.current.dispose();
        scrollDisposableRef.current = null;
      }
      editorInstanceRef.current = null;
    };
  }, []);

  const handleToolbarAction = useCallback(
    (action: ToolbarAction) => {
      const editorInstance = editorInstanceRef.current;
      if (!editorInstance) {
        return;
      }

      const selection = editorInstance.getSelection();
      const model = editorInstance.getModel();
      if (!selection || !model) {
        return;
      }

      const selectedText = model.getValueInRange(selection);
      const { text: replaceText, select } = buildToolbarEdit(action, selectedText, {
        bold: t('snippets.bold'),
        italic: t('snippets.italic'),
        heading: t('snippets.heading'),
        code: t('snippets.code'),
        quote: t('snippets.quote'),
        bullet: t('snippets.bullet'),
        todo: t('snippets.todo'),
        wikilink: t('snippets.wikilink'),
        tableHeader: (index) => t('snippets.tableHeader', { index }),
        tableCell: (index) => t('snippets.tableCell', { index }),
      });

      editorInstance.executeEdits('toolbar-action', [
        {
          range: selection,
          text: replaceText,
          forceMoveMarkers: true,
        },
      ]);

      if (!selectedText && select) {
        const startLine = selection.startLineNumber;
        const startCol = selection.startColumn + select.startOffset;
        editorInstance.setSelection({
          startLineNumber: startLine,
          startColumn: startCol,
          endLineNumber: startLine,
          endColumn: startCol + select.length,
        });
      }

      editorInstance.focus();
    },
    [t],
  );

  // Monaco's hotkeys are registered once on mount; they call whichever toolbar handler is current through this ref.
  useLayoutEffect(() => {
    handleToolbarActionRef.current = handleToolbarAction;
  }, [handleToolbarAction]);

  const editorPane = (
    <div
      className={cn(
        'min-w-0 min-h-0 flex-1 border rounded-md overflow-hidden bg-background flex flex-col',
        isMobile && mobileMode !== 'edit' && 'hidden',
      )}
    >
      <WikiEditorToolbar onAction={handleToolbarAction} />
      <div className="flex-1 min-h-0">
        <LazyMonacoEditor
          height="100%"
          language="markdown"
          value={value}
          onChange={(val) => onChange(val ?? '')}
          onMount={handleEditorDidMount}
          options={{
            minimap: { enabled: false },
            lineNumbers: 'off',
            glyphMargin: false,
            folding: true,
            lineDecorationsWidth: 0,
            lineNumbersMinChars: 0,
            wordWrap: 'on',
            placeholder,
            padding: { top: 12, bottom: 12 },
            fontSize: 13,
            fontFamily: 'var(--font-mono)',
            scrollBeyondLastLine: false,
            renderLineHighlight: 'none',
            hideCursorInOverviewRuler: true,
            overviewRulerBorder: false,
            scrollbar: {
              vertical: 'visible',
              horizontal: 'hidden',
            },
            automaticLayout: true,
          }}
        />
      </div>
    </div>
  );

  const previewPane = (
    <div
      ref={previewContainerRef}
      data-testid="wiki-markdown-preview"
      className={cn(
        'min-w-0 min-h-0 flex-1 border rounded-md overflow-y-auto bg-background p-4',
        isMobile && mobileMode !== 'preview' && 'hidden',
      )}
    >
      <MarkdownContent
        content={previewSource}
        sources={[]}
        messageId={`wiki-preview-${messageIdSuffix}`}
        isStreaming={false}
      />
    </div>
  );

  return (
    <div className={cn('flex flex-col min-h-0 flex-1 w-full gap-2', className)}>
      {isMobile && (
        <div className="flex gap-2">
          <Button
            type="button"
            size="sm"
            variant={mobileMode === 'edit' ? 'default' : 'outline'}
            onClick={() => setMobileMode('edit')}
          >
            <IconEdit className="w-4 h-4 mr-1.5" />
            {t('edit')}
          </Button>
          <Button
            type="button"
            size="sm"
            variant={mobileMode === 'preview' ? 'default' : 'outline'}
            onClick={() => setMobileMode('preview')}
          >
            <IconEye className="w-4 h-4 mr-1.5" />
            {t('preview')}
          </Button>
        </div>
      )}
      <div className={cn('min-h-0 flex-1 gap-3', isMobile ? 'flex' : 'grid grid-cols-2')}>
        {editorPane}
        {previewPane}
      </div>
    </div>
  );
}
