/**
 * [INPUT]
 * - @codemirror/{state,view,commands} (POS: 本地代码编辑器引擎)
 * - ./code-editor-facade / ./editor-extensions (POS: monaco 风格门面与共享扩展)
 *
 * [OUTPUT]
 * - CodeEditorImpl: 单栏受控/非受控代码编辑器；onMount 交付兼容门面与 monaco 对象。
 *
 * [POS]
 * 替代 Monaco 编辑器的 CodeMirror 6 实现：保留 value/defaultValue/onChange/onMount/options/theme 语义，
 * 主题跟随应用明暗，语言与只读/换行/字号变更通过 Compartment 热更新。
 */
import React, { useEffect, useRef } from 'react';
import { EditorState, Prec } from '@codemirror/state';
import { EditorView, keymap } from '@codemirror/view';
import { useTheme } from '@/lib/theme';
import type { EditorProps } from '@/lib/code-editor-types';
import { EditorFacade, monacoFacade } from './code-editor-facade';
import {
  baseExtensions,
  createEditorCompartments,
  editorTheme,
  languageName,
  loadLanguageExtension,
  sizeStyle,
} from './editor-extensions';

export function CodeEditorImpl(props: EditorProps) {
  const { resolvedTheme } = useTheme();
  const isDark = resolvedTheme === 'dark';
  const isDarkRef = useRef(isDark);
  isDarkRef.current = isDark;
  const optionsRef = useRef(props.options ?? {});
  optionsRef.current = props.options ?? {};
  const readOnlyOption = props.options?.readOnly;
  const wordWrapOption = props.options?.wordWrap;
  const fontSizeOption = props.options?.fontSize;
  const containerRef = useRef<HTMLDivElement>(null);
  const viewRef = useRef<EditorView | null>(null);
  const facadeRef = useRef<EditorFacade | null>(null);
  const propsRef = useRef(props);
  propsRef.current = props;
  const suppressedRef = useRef(false);
  const languageLoadRef = useRef(0);
  const compartments = useRef(createEditorCompartments());

  useEffect(() => {
    const container = containerRef.current;
    if (!container) {
      return;
    }
    const current = propsRef.current;
    const language = languageName(current.language ?? current.defaultLanguage, current.path);
    const options = current.options ?? {};
    const state = EditorState.create({
      doc: current.value ?? current.defaultValue ?? '',
      extensions: [
        ...baseExtensions(options, isDarkRef.current, language, compartments.current),
        EditorView.updateListener.of((update) => {
          if (update.docChanged) {
            facadeRef.current?.notifyContentChanged();
            if (!suppressedRef.current) {
              propsRef.current.onChange?.(update.state.doc.toString());
            }
          }
          if (update.selectionSet) {
            facadeRef.current?.notifySelectionChanged();
          }
        }),
      ],
    });
    const view = new EditorView({ state, parent: container });
    const facade = new EditorFacade(view);
    facade.onKeyBindingChange = () => {
      view.dispatch({
        effects: compartments.current.keymap.reconfigure(
          Prec.highest(keymap.of(facade.getKeyBindings())),
        ),
      });
    };
    viewRef.current = view;
    facadeRef.current = facade;
    propsRef.current.onMount?.(facade, monacoFacade);
    return () => {
      facadeRef.current = null;
      viewRef.current = null;
      facade.dispose();
    };
  }, []);

  useEffect(() => {
    const view = viewRef.current;
    if (!view || props.value === undefined || view.state.doc.toString() === props.value) {
      return;
    }
    suppressedRef.current = true;
    try {
      view.dispatch({ changes: { from: 0, to: view.state.doc.length, insert: props.value } });
    } finally {
      suppressedRef.current = false;
    }
  }, [props.value]);

  useEffect(() => {
    const view = viewRef.current;
    if (!view) {
      return;
    }
    const requestId = ++languageLoadRef.current;
    const name = languageName(props.language ?? props.defaultLanguage, props.path);
    void loadLanguageExtension(name).then((extension) => {
      const currentView = viewRef.current;
      if (requestId !== languageLoadRef.current || !currentView || currentView !== view) {
        return;
      }
      currentView.dispatch({
        effects: compartments.current.language.reconfigure(extension),
      });
    });
  }, [props.language, props.defaultLanguage, props.path]);

  useEffect(() => {
    const view = viewRef.current;
    if (!view) {
      return;
    }
    const options = optionsRef.current;
    view.dispatch({
      effects: [
        compartments.current.theme.reconfigure(editorTheme(options, isDark)),
        compartments.current.readOnly.reconfigure([
          EditorState.readOnly.of(Boolean(options.readOnly)),
          EditorView.editable.of(!options.readOnly),
        ]),
        compartments.current.wrap.reconfigure(options.wordWrap === 'on' ? EditorView.lineWrapping : []),
      ],
    });
  }, [isDark, readOnlyOption, wordWrapOption, fontSizeOption]);

  return <div ref={containerRef} style={sizeStyle(props.height)} className="h-full w-full overflow-hidden" />;
}
