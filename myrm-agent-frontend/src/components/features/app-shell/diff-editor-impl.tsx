/**
 * [INPUT]
 * - @codemirror/merge::{MergeView, unifiedMergeView} (POS: 并排/内联 diff 引擎)
 * - ./code-editor-facade / ./editor-extensions
 *
 * [OUTPUT]
 * - DiffEditorImpl: 并排（MergeView）或内联（unifiedMergeView）diff 编辑器，暴露 getModifiedEditor/getOriginalEditor。
 *
 * [POS]
 * 替代 Monaco DiffEditor：保留 original/modified/language/options/onMount/onChange 语义与只读保护，
 * 并排模式两栏共享主题与语言扩展，内联模式支持可编辑修订。
 */
import React, { useEffect, useRef } from 'react';
import { EditorState } from '@codemirror/state';
import { MergeView, unifiedMergeView } from '@codemirror/merge';
import { EditorView } from '@codemirror/view';
import { useTheme } from '@/lib/theme';
import type { DiffEditorProps, IStandaloneDiffEditor } from '@/lib/code-editor-types';
import { EditorFacade, monacoFacade } from './code-editor-facade';
import { baseExtensions, createEditorCompartments, languageName, loadLanguageExtension, sizeStyle } from './editor-extensions';

type DiffEditorWithTheme = DiffEditorProps & { isDark: boolean };

function SideBySideDiffEditor(props: DiffEditorWithTheme) {
  const { isDark } = props;
  const containerRef = useRef<HTMLDivElement>(null);
  const propsRef = useRef(props);
  propsRef.current = props;
  const viewsRef = useRef<{ a: EditorView; b: EditorView } | null>(null);
  const mergeCompartmentsRef = useRef<{ a: ReturnType<typeof createEditorCompartments>; b: ReturnType<typeof createEditorCompartments> } | null>(null);
  const languageLoadRef = useRef(0);
  const suppressRef = useRef(false);
  const options = props.options ?? {};
  const readOnly = Boolean(options.readOnly);
  const language = languageName(props.language);

  useEffect(() => {
    const container = containerRef.current;
    if (!container) {
      return;
    }
    const current = propsRef.current;
    const originalReadOnly = !current.options?.originalEditable;
    const facadeRef: { current: EditorFacade | null } = { current: null };
    const aCompartments = createEditorCompartments();
    const bCompartments = createEditorCompartments();
    const merge = new MergeView({
      a: {
        doc: current.original ?? '',
        extensions: baseExtensions({ ...current.options, readOnly: originalReadOnly }, isDark, language, aCompartments),
      },
      b: {
        doc: current.modified ?? '',
        extensions: [
          ...baseExtensions({ ...current.options, readOnly }, isDark, language, bCompartments),
          EditorView.updateListener.of((update) => {
            if (update.docChanged && !suppressRef.current) {
              facadeRef.current?.notifyContentChanged();
              if (!readOnly) {
                propsRef.current.onChange?.(update.state.doc.toString());
              }
            }
            if (update.selectionSet) {
              facadeRef.current?.notifySelectionChanged();
            }
          }),
        ],
      },
      parent: container,
      highlightChanges: true,
      gutter: true,
    });
    const modifiedFacade = new EditorFacade(merge.b);
    const originalFacade = new EditorFacade(merge.a);
    facadeRef.current = modifiedFacade;
    viewsRef.current = { a: merge.a, b: merge.b };
    mergeCompartmentsRef.current = { a: aCompartments, b: bCompartments };
    const diffFacade: IStandaloneDiffEditor = {
      getModifiedEditor: () => modifiedFacade,
      getOriginalEditor: () => originalFacade,
      dispose: () => merge.destroy(),
    };
    propsRef.current.onMount?.(diffFacade, monacoFacade);
    return () => {
      viewsRef.current = null;
      mergeCompartmentsRef.current = null;
      facadeRef.current = null;
      diffFacade.dispose();
    };
  }, [isDark, language, readOnly]);

  useEffect(() => {
    const requestId = ++languageLoadRef.current;
    void loadLanguageExtension(language).then((extension) => {
      const views = viewsRef.current;
      const activeCompartments = mergeCompartmentsRef.current;
      if (requestId !== languageLoadRef.current || !views || !activeCompartments) {
        return;
      }
      views.a.dispatch({ effects: activeCompartments.a.language.reconfigure(extension) });
      views.b.dispatch({ effects: activeCompartments.b.language.reconfigure(extension) });
    });
  }, [language, isDark, readOnly]);

  useEffect(() => {
    const views = viewsRef.current;
    if (!views) {
      return;
    }
    if (props.original !== undefined && views.a.state.doc.toString() !== props.original) {
      suppressRef.current = true;
      try {
        views.a.dispatch({ changes: { from: 0, to: views.a.state.doc.length, insert: props.original } });
      } finally {
        suppressRef.current = false;
      }
    }
    if (props.modified !== undefined && views.b.state.doc.toString() !== props.modified) {
      suppressRef.current = true;
      try {
        views.b.dispatch({ changes: { from: 0, to: views.b.state.doc.length, insert: props.modified } });
      } finally {
        suppressRef.current = false;
      }
    }
  }, [props.original, props.modified]);

  return <div ref={containerRef} style={sizeStyle(props.height)} className="h-full w-full overflow-hidden" />;
}

function UnifiedDiffEditor(props: DiffEditorWithTheme) {
  const { isDark } = props;
  const containerRef = useRef<HTMLDivElement>(null);
  const propsRef = useRef(props);
  propsRef.current = props;
  const viewRef = useRef<EditorView | null>(null);
  const facadeRef = useRef<EditorFacade | null>(null);
  const compartmentsRef = useRef<ReturnType<typeof createEditorCompartments> | null>(null);
  const languageLoadRef = useRef(0);
  const suppressRef = useRef(false);
  const options = props.options ?? {};
  const readOnly = Boolean(options.readOnly);
  const language = languageName(props.language);

  useEffect(() => {
    const container = containerRef.current;
    if (!container) {
      return;
    }
    const current = propsRef.current;
    const compartments = createEditorCompartments();
    const state = EditorState.create({
      doc: current.modified ?? '',
      extensions: [
        ...baseExtensions(current.options ?? {}, isDark, language, compartments),
        EditorView.updateListener.of((update) => {
          if (update.docChanged && !suppressRef.current) {
            facadeRef.current?.notifyContentChanged();
            if (!readOnly) {
              propsRef.current.onChange?.(update.state.doc.toString());
            }
          }
          if (update.selectionSet) {
            facadeRef.current?.notifySelectionChanged();
          }
        }),
        ...unifiedMergeView({
          original: current.original ?? '',
          highlightChanges: true,
          gutter: true,
          mergeControls: !readOnly,
        }),
      ],
    });
    const view = new EditorView({ state, parent: container });
    const facade = new EditorFacade(view);
    viewRef.current = view;
    facadeRef.current = facade;
    compartmentsRef.current = compartments;
    const diffFacade: IStandaloneDiffEditor = {
      getModifiedEditor: () => facade,
      getOriginalEditor: () => facade,
      dispose: () => facade.dispose(),
    };
    current.onMount?.(diffFacade, monacoFacade);
    return () => {
      facadeRef.current = null;
      compartmentsRef.current = null;
      viewRef.current = null;
      diffFacade.dispose();
    };
  }, [isDark, language, readOnly, props.original]);

  useEffect(() => {
    const view = viewRef.current;
    if (!view) {
      return;
    }
    const requestId = ++languageLoadRef.current;
    void loadLanguageExtension(language).then((extension) => {
      const currentView = viewRef.current;
      const activeCompartments = compartmentsRef.current;
      if (requestId !== languageLoadRef.current || !currentView || currentView !== view || !activeCompartments) {
        return;
      }
      currentView.dispatch({ effects: activeCompartments.language.reconfigure(extension) });
    });
  }, [language, isDark, readOnly]);

  useEffect(() => {
    const view = viewRef.current;
    if (!view || props.modified === undefined || view.state.doc.toString() === props.modified) {
      return;
    }
    suppressRef.current = true;
    try {
      view.dispatch({ changes: { from: 0, to: view.state.doc.length, insert: props.modified } });
    } finally {
      suppressRef.current = false;
    }
  }, [props.modified]);

  return <div ref={containerRef} style={sizeStyle(props.height)} className="h-full w-full overflow-hidden" />;
}

export function DiffEditorImpl(props: DiffEditorProps) {
  const { resolvedTheme } = useTheme();
  const isDark = resolvedTheme === 'dark';
  const sideBySide = props.options?.renderSideBySide !== false;
  return sideBySide ? <SideBySideDiffEditor {...props} isDark={isDark} /> : <UnifiedDiffEditor {...props} isDark={isDark} />;
}
