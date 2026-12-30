/**
 * [INPUT] CodeMirror 语言包与主题/命令扩展
 * [OUTPUT] languageName / loadLanguageExtension / baseExtensions / editorTheme
 * [POS] CodeMirror 编辑器的共享扩展组装；单栏与 diff 编辑器共用同一主题、快捷键、补全与只读语义。
 */
import type React from 'react';
import { autocompletion } from '@codemirror/autocomplete';
import { defaultKeymap, history, historyKeymap, indentWithTab } from '@codemirror/commands';
import { bracketMatching, foldGutter, indentOnInput } from '@codemirror/language';
import { highlightSelectionMatches, searchKeymap } from '@codemirror/search';
import { Compartment, EditorState, Prec } from '@codemirror/state';
import type { Extension } from '@codemirror/state';
import { drawSelection, dropCursor, EditorView, highlightActiveLine, keymap, lineNumbers, placeholder } from '@codemirror/view';
import { oneDark } from '@codemirror/theme-one-dark';
import type { CodeEditorOptions } from '@/lib/code-editor-types';
import { completionSourceForLanguage, lineHighlightField } from './code-editor-facade';

export function languageName(language?: string, path?: string): string {
  if (language) {
    const value = language.toLowerCase();
    const aliases: Record<string, string> = {
      js: 'javascript',
      jsx: 'javascript',
      ts: 'typescript',
      tsx: 'typescript',
      py: 'python',
      md: 'markdown',
      sh: 'shell',
      bash: 'shell',
      yml: 'yaml',
    };
    return aliases[value] ?? value;
  }
  const source = path ?? '';
  const extension = source.includes('.') ? source.split('.').pop()?.toLowerCase() ?? '' : '';
  const byExtension: Record<string, string> = {
    js: 'javascript',
    jsx: 'javascript',
    ts: 'typescript',
    tsx: 'typescript',
    py: 'python',
    md: 'markdown',
    json: 'json',
    html: 'html',
    htm: 'html',
    css: 'css',
    scss: 'css',
    sql: 'sql',
    yaml: 'yaml',
    yml: 'yaml',
    xml: 'xml',
    svg: 'xml',
  };
  return byExtension[extension] ?? 'plaintext';
}

/** Loads only the grammar package needed by the selected language. */
export async function loadLanguageExtension(name: string): Promise<Extension> {
  switch (name) {
    case 'javascript':
    case 'jsx': {
      const { javascript } = await import('@codemirror/lang-javascript');
      return javascript({ jsx: true });
    }
    case 'typescript':
    case 'tsx': {
      const { javascript } = await import('@codemirror/lang-javascript');
      return javascript({ jsx: true, typescript: true });
    }
    case 'python': {
      const { python } = await import('@codemirror/lang-python');
      return python();
    }
    case 'json': {
      const { json } = await import('@codemirror/lang-json');
      return json();
    }
    case 'markdown': {
      const { markdown } = await import('@codemirror/lang-markdown');
      return markdown();
    }
    case 'html': {
      const { html } = await import('@codemirror/lang-html');
      return html();
    }
    case 'css': {
      const { css } = await import('@codemirror/lang-css');
      return css();
    }
    case 'sql': {
      const { sql } = await import('@codemirror/lang-sql');
      return sql();
    }
    case 'yaml': {
      const { yaml } = await import('@codemirror/lang-yaml');
      return yaml();
    }
    case 'xml': {
      const { xml } = await import('@codemirror/lang-xml');
      return xml();
    }
    default:
      return [];
  }
}

export function editorTheme(options: CodeEditorOptions, isDark: boolean): Extension {
  const paddingTop = options.padding?.top ?? 0;
  const paddingBottom = options.padding?.bottom ?? 0;
  return [
    isDark ? oneDark : [],
    EditorView.theme({
      '&': { height: '100%', backgroundColor: 'var(--background)', color: 'var(--foreground)' },
      '.cm-scroller': {
        fontFamily: options.fontFamily ?? 'var(--font-mono)',
        fontSize: `${options.fontSize ?? 13}px`,
        overflow: 'auto',
      },
      '.cm-content': { paddingTop: `${paddingTop}px`, paddingBottom: `${paddingBottom}px` },
      '.cm-gutters': { backgroundColor: 'var(--background)', border: 'none' },
      '&.cm-focused': { outline: 'none' },
    }),
    EditorView.baseTheme({
      '.cm-mergeView': { height: '100%', overflow: 'auto' },
      '.cm-mergeViewEditors': { minHeight: '0' },
      '.cm-mergeView .cm-editor': { height: 'auto' },
    }),
  ];
}

export interface EditorExtensionSet {
  language: Compartment;
  keymap: Compartment;
  readOnly: Compartment;
  wrap: Compartment;
  theme: Compartment;
}

export function createEditorCompartments(): EditorExtensionSet {
  return {
    language: new Compartment(),
    keymap: new Compartment(),
    readOnly: new Compartment(),
    wrap: new Compartment(),
    theme: new Compartment(),
  };
}

export function baseExtensions(options: CodeEditorOptions, isDark: boolean, languageId: string, compartments: EditorExtensionSet): Extension[] {
  return [
    options.lineNumbers === 'off' ? [] : lineNumbers(),
    history(),
    drawSelection(),
    dropCursor(),
    bracketMatching(),
    indentOnInput(),
    highlightSelectionMatches(),
    options.folding ? foldGutter() : [],
    highlightActiveLine(),
    placeholder(options.placeholder ?? ''),
    keymap.of([...defaultKeymap, ...searchKeymap, ...historyKeymap, indentWithTab]),
    Prec.highest(compartments.keymap.of(keymap.of([]))),
    compartments.wrap.of(options.wordWrap === 'on' ? EditorView.lineWrapping : []),
    compartments.readOnly.of([
      EditorState.readOnly.of(Boolean(options.readOnly)),
      EditorView.editable.of(!options.readOnly),
    ]),
    compartments.theme.of(editorTheme(options, isDark)),
    compartments.language.of([]),
    EditorState.tabSize.of(options.tabSize ?? 2),
    EditorView.contentAttributes.of(options.ariaLabel ? { 'aria-label': options.ariaLabel } : {}),
    autocompletion({ override: [completionSourceForLanguage(languageId)] }),
  ];
}

export function sizeStyle(value: number | string | undefined): React.CSSProperties {
  if (value === undefined) {
    return { height: '100%', width: '100%' };
  }
  return { height: typeof value === 'number' ? `${value}px` : value, width: '100%' };
}
