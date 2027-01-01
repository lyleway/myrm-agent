/**
 * [INPUT] CodeMirror 6 编辑器实现
 * [OUTPUT] 与既有编辑器调用方兼容的编辑器/模型/范围/挂载点类型契约。
 * [POS] 替代 monaco-editor 与 @monaco-editor/react 的公开类型面，供 19 个调用方与全局 E2E 声明引用。
 */
import type React from 'react';

export interface IPosition {
  lineNumber: number;
  column: number;
}

export interface IRange {
  startLineNumber: number;
  startColumn: number;
  endLineNumber: number;
  endColumn: number;
}

export interface ISelectionRange extends IRange {
  isEmpty(): boolean;
}

export interface ModelDeltaDecoration {
  range: IRange;
  options: {
    isWholeLine?: boolean;
    className?: string;
    linesDecorationsClassName?: string;
    marginClassName?: string;
  };
}

export interface IDisposable {
  dispose(): void;
}

export interface ITextModel {
  getValue(): string;
  setValue(value: string): void;
  getValueInRange(range: IRange): string;
  getLinesContent(): string[];
  setEOL(sequence: number): void;
}

export interface StandaloneCodeEditor {
  getModel(): ITextModel | null;
  getValue(): string;
  deltaDecorations(oldDecorations: string[], newDecorations: ModelDeltaDecoration[]): string[];
  revealLineInCenter(lineNumber: number): void;
  getSelection(): ISelectionRange | null;
  setSelection(range: IRange): void;
  executeEdits(source: string | undefined, edits: Array<{ range: IRange; text: string; forceMoveMarkers?: boolean }>): boolean;
  addCommand(keybinding: number, handler: () => void): string | null;
  onDidChangeCursorSelection(listener: () => void): IDisposable;
  onDidChangeModelContent(listener: () => void): IDisposable;
  onDidScrollChange(listener: (event: { scrollTop: number }) => void): IDisposable;
  getScrolledVisiblePosition(position: IPosition): { top: number; left: number; height: number } | null;
  getDomNode(): HTMLElement | null;
  getLayoutInfo(): { height: number };
  getScrollHeight(): number;
  getScrollTop(): number;
  setScrollTop(value: number): void;
  focus(): void;
  saveViewState(): { anchor: number; head: number; scrollTop: number } | null;
  restoreViewState(state: { anchor: number; head: number; scrollTop: number } | null): void;
  dispose(): void;
}

export interface IStandaloneDiffEditor {
  getModifiedEditor(): StandaloneCodeEditor;
  getOriginalEditor(): StandaloneCodeEditor;
  dispose(): void;
}

export interface CompletionItem {
  label: string | { label: string };
  kind?: number;
  insertText: string;
  detail?: string;
  range?: IRange;
}

export interface CompletionProvider {
  triggerCharacters?: string[];
  provideCompletionItems(
    model: Pick<ITextModel, 'getValue' | 'getValueInRange'>,
    position: IPosition,
  ): { suggestions: CompletionItem[] } | Promise<{ suggestions: CompletionItem[] }>;
}

export interface Monaco {
  Range: new (startLineNumber: number, startColumn: number, endLineNumber: number, endColumn: number) => IRange;
  KeyMod: { CtrlCmd: number; Shift: number; Alt: number };
  KeyCode: { KeyS: number; KeyB: number; KeyI: number; KeyK: number };
  editor: { EndOfLineSequence: { LF: number; CRLF: number } };
  languages: {
    CompletionItemKind: { Variable: number };
    registerCompletionItemProvider(languageId: string, provider: CompletionProvider): IDisposable;
  };
  typescript: {
    typescriptDefaults: { setDiagnosticsOptions(options: { noSemanticValidation?: boolean; noSuggestionDiagnostics?: boolean }): void };
    javascriptDefaults: { setDiagnosticsOptions(options: { noSemanticValidation?: boolean; noSuggestionDiagnostics?: boolean }): void };
  };
}

export interface CodeEditorOptions {
  readOnly?: boolean;
  lineNumbers?: 'on' | 'off';
  wordWrap?: 'on' | 'off';
  fontSize?: number;
  fontFamily?: string;
  tabSize?: number;
  padding?: { top?: number; bottom?: number };
  ariaLabel?: string;
  renderSideBySide?: boolean;
  originalEditable?: boolean;
  placeholder?: string;
  [key: string]: unknown;
}

export interface EditorProps {
  value?: string;
  defaultValue?: string;
  defaultLanguage?: string;
  language?: string;
  path?: string;
  height?: string | number;
  width?: string | number;
  onChange?: (value: string | undefined) => void;
  onMount?: (editor: StandaloneCodeEditor, monaco: Monaco) => void;
  options?: CodeEditorOptions;
  theme?: string;
  loading?: React.ReactNode;
  saveViewState?: boolean;
}

export interface DiffEditorProps {
  original?: string;
  modified?: string;
  language?: string;
  height?: string | number;
  width?: string | number;
  onChange?: (value: string | undefined) => void;
  onMount?: (editor: IStandaloneDiffEditor, monaco: Monaco) => void;
  options?: CodeEditorOptions;
  theme?: string;
  loading?: React.ReactNode;
}

export type OnMount = (editor: StandaloneCodeEditor, monaco: Monaco) => void;
export type DiffOnMount = (editor: IStandaloneDiffEditor, monaco: Monaco) => void;

export namespace editor {
  export type IStandaloneCodeEditor = StandaloneCodeEditor;
  export type IModelDeltaDecoration = ModelDeltaDecoration;
  export type IRange = import('./code-editor-types').ISelectionRange;
}
